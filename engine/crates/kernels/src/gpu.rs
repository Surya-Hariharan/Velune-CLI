//! Optional synchronous compute path for packed expert projections.
mod monitor;
use crate::{GpuStats, Matrix};
use contracts::{EngineError, ErrorCode, Result};
use std::{cell::Cell, time::Instant};
use wgpu::util::DeviceExt;
use wgpu::{Buffer, BufferUsages as Usage};

pub struct Gpu {
    device: wgpu::Device,
    queue: wgpu::Queue,
    pipeline: wgpu::ComputePipeline,
    pub name: String,
    monitor: Option<monitor::Monitor>,
    stats: Cell<GpuStats>,
}

pub struct ExpertInput<'a> {
    pub gate: &'a Resident,
    pub up: &'a Resident,
    pub down: &'a Resident,
    pub x: &'a [f32],
}

impl ExpertInput<'_> {
    pub fn rows(&self) -> u64 {
        self.x.len() as u64 / u64::from(self.gate.shape[0])
    }
}

pub struct Resident {
    weights: Buffer,
    shape: [u32; 4],
}

fn failure(e: impl std::fmt::Display) -> EngineError {
    EngineError::new(ErrorCode::ExecutionFailed, format!("GPU: {e}"))
}

impl Gpu {
    pub fn open() -> Result<Self> {
        let instance = wgpu::Instance::default();
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions {
            power_preference: wgpu::PowerPreference::HighPerformance,
            ..Default::default()
        }))
        .map_err(failure)?;
        let info = adapter.get_info();
        if info.device_type != wgpu::DeviceType::DiscreteGpu {
            return Err(EngineError::unsupported("a discrete GPU is required"));
        }
        let (device, queue) =
            pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor::default()))
                .map_err(failure)?;
        device.push_error_scope(wgpu::ErrorFilter::Validation);
        let module = device.create_shader_module(wgpu::include_wgsl!("matvec.wgsl"));
        let pipeline = device.create_compute_pipeline(&wgpu::ComputePipelineDescriptor {
            label: Some("packed projection"),
            layout: None,
            module: &module,
            entry_point: Some("main"),
            compilation_options: Default::default(),
            cache: None,
        });
        if let Some(err) = pollster::block_on(device.pop_error_scope()) {
            return Err(failure(err));
        }
        Ok(Self {
            device,
            queue,
            pipeline,
            monitor: monitor::Monitor::open(&info),
            name: info.name,
            stats: Cell::default(),
        })
    }

    /// Selected adapter capacity and free bytes, including other processes.
    pub fn memory(&self) -> Option<(u64, u64)> {
        self.monitor.as_ref()?.read()
    }

    /// Backend allocations and reserved blocks may include host-visible heaps.
    pub fn allocations(&self) -> Option<(u64, u64)> {
        self.device
            .generate_allocator_report()
            .map(|r| (r.total_allocated_bytes, r.total_reserved_bytes))
    }

    pub fn stats(&self) -> GpuStats {
        self.stats.get()
    }
    fn record(&self, f: impl FnOnce(&mut GpuStats)) {
        let mut stats = self.stats.get();
        f(&mut stats);
        self.stats.set(stats);
    }

    fn buffer(&self, bytes: &[u8], usage: Usage) -> Buffer {
        self.record(|s| s.buffer_creations += 1);
        self.device
            .create_buffer_init(&wgpu::util::BufferInitDescriptor {
                label: None,
                contents: bytes,
                usage,
            })
    }

    pub fn upload(&self, m: &Matrix) -> Result<Resident> {
        let (cols, rows) = (m.columns(), m.rows());
        let (bytes, encoding) = m.packed_data();
        if cols == 0
            || rows == 0
            || rows > 65535
            || cols.checked_mul(rows).is_none_or(|n| n > u32::MAX as usize)
            || bytes.len() > self.device.limits().max_storage_buffer_binding_size as usize
        {
            return Err(EngineError::unsupported(
                "GPU projection exceeds device limits",
            ));
        }
        self.device.push_error_scope(wgpu::ErrorFilter::OutOfMemory);
        let started = Instant::now();
        let weights = self.buffer(bytes, Usage::STORAGE);
        self.record(|s| {
            s.weight_upload_bytes += bytes.len() as u64;
            s.weight_upload += started.elapsed();
        });
        if let Some(err) = pollster::block_on(self.device.pop_error_scope()) {
            return Err(failure(err));
        }
        Ok(Resident {
            weights,
            shape: [cols as u32, rows as u32, encoding.id, 0],
        })
    }

    pub fn multiply(&self, m: &Resident, x: &[f32]) -> Result<Vec<f32>> {
        let count = self.batch(m, x)?;
        let mut encoder = self.device.create_command_encoder(&Default::default());
        self.record(|s| s.activation_upload_bytes += std::mem::size_of_val(x) as u64);
        let input = self.buffer(bytemuck::cast_slice(x), Usage::STORAGE);
        let output = self.output(m, count);
        self.project(&mut encoder, m, &input, &output, false);
        self.finish(encoder, output)
    }

    /// Keep the intermediate activations on the device. Each compute pass
    /// completes its writes before the following pass reads those activations.
    pub fn expert(
        &self,
        gate: &Resident,
        up: &Resident,
        down: &Resident,
        x: &[f32],
    ) -> Result<Vec<f32>> {
        self.experts(&[ExpertInput { gate, up, down, x }])
    }

    /// Outputs are concatenated in input order. Share one submission and mapping
    /// across the layer without padding ragged token groups.
    pub fn experts(&self, jobs: &[ExpertInput<'_>]) -> Result<Vec<f32>> {
        if jobs.is_empty() || jobs.len() > 8 {
            return Err(EngineError::invalid_request("invalid expert group"));
        }
        let mut total = 0_u64;
        let mut rows = 0;
        for job in jobs {
            if job.gate.shape[..2] != job.up.shape[..2]
                || job.gate.shape[1] != job.down.shape[0]
                || job.gate.shape[0] != job.down.shape[1]
            {
                return Err(EngineError::invalid_request(
                    "incompatible expert dimensions",
                ));
            }
            rows += self.batch(job.gate, job.x)?;
            total += std::mem::size_of_val(job.x) as u64;
        }
        if rows > 256 || total > self.device.limits().max_buffer_size {
            return Err(EngineError::invalid_request(
                "GPU group exceeds staging limits",
            ));
        }
        self.record(|s| s.activation_upload_bytes += total);
        let mut encoder = self.device.create_command_encoder(&Default::default());
        let readback = self.readback(total);
        let mut offset = 0;
        for job in jobs {
            let count = self.batch(job.gate, job.x)?;
            let input = self.buffer(bytemuck::cast_slice(job.x), Usage::STORAGE);
            let hidden = self.output(job.gate, count);
            let output = self.output(job.down, count);
            self.project(&mut encoder, job.gate, &input, &hidden, false);
            self.project(&mut encoder, job.up, &input, &hidden, true);
            self.project(&mut encoder, job.down, &hidden, &output, false);
            encoder.copy_buffer_to_buffer(&output, 0, &readback, offset, output.size());
            offset += output.size();
        }
        self.submit(encoder, readback)
    }

    fn batch(&self, m: &Resident, x: &[f32]) -> Result<u32> {
        let cols = m.shape[0] as usize;
        let count = x.len() / cols;
        let max = self.device.limits().max_storage_buffer_binding_size as usize;
        if !x.len().is_multiple_of(cols)
            || !(1..=256).contains(&count)
            || count * m.shape[1] as usize * 4 > max
            || std::mem::size_of_val(x) > max
        {
            return Err(EngineError::invalid_request("invalid GPU batch size"));
        }
        Ok(count as u32)
    }

    fn output(&self, m: &Resident, count: u32) -> Buffer {
        self.record(|s| s.buffer_creations += 1);
        self.device.create_buffer(&wgpu::BufferDescriptor {
            label: None,
            size: u64::from(count) * u64::from(m.shape[1]) * 4,
            usage: Usage::STORAGE | Usage::COPY_SRC,
            mapped_at_creation: false,
        })
    }

    fn project(
        &self,
        encoder: &mut wgpu::CommandEncoder,
        m: &Resident,
        input: &Buffer,
        output: &Buffer,
        gated: bool,
    ) {
        let mut dimensions = m.shape;
        dimensions[3] = u32::from(gated);
        let shape = self.buffer(bytemuck::cast_slice(&dimensions), Usage::UNIFORM);
        let count = output.size() / (u64::from(m.shape[1]) * 4);
        let buffers = [&m.weights, input, output, &shape];
        let entries: Vec<_> = buffers
            .iter()
            .enumerate()
            .map(|(i, b)| wgpu::BindGroupEntry {
                binding: i as u32,
                resource: b.as_entire_binding(),
            })
            .collect();
        let group = self.device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: None,
            layout: &self.pipeline.get_bind_group_layout(0),
            entries: &entries,
        });
        let mut pass = encoder.begin_compute_pass(&Default::default());
        pass.set_pipeline(&self.pipeline);
        pass.set_bind_group(0, &group, &[]);
        pass.dispatch_workgroups(m.shape[1], count as u32, 1);
    }

    fn finish(&self, mut encoder: wgpu::CommandEncoder, output: Buffer) -> Result<Vec<f32>> {
        let len = output.size();
        let readback = self.readback(len);
        encoder.copy_buffer_to_buffer(&output, 0, &readback, 0, len);
        self.submit(encoder, readback)
    }

    fn readback(&self, len: u64) -> Buffer {
        self.record(|s| s.buffer_creations += 1);
        self.device.create_buffer(&wgpu::BufferDescriptor {
            label: None,
            size: len,
            usage: Usage::MAP_READ | Usage::COPY_DST,
            mapped_at_creation: false,
        })
    }

    fn submit(&self, encoder: wgpu::CommandEncoder, readback: Buffer) -> Result<Vec<f32>> {
        let start = Instant::now();
        self.queue.submit([encoder.finish()]);
        self.record(|s| {
            s.submissions += 1;
            s.submit += start.elapsed();
            s.readback_bytes += readback.size();
        });
        let wait = Instant::now();
        let (tx, rx) = std::sync::mpsc::channel();
        readback.slice(..).map_async(wgpu::MapMode::Read, move |r| {
            let _ = tx.send(r);
        });
        self.device.poll(wgpu::PollType::Wait).map_err(failure)?;
        rx.recv().map_err(failure)?.map_err(failure)?;
        self.record(|s| s.wait += wait.elapsed());
        let values =
            bytemuck::cast_slice::<u8, f32>(&readback.slice(..).get_mapped_range()).to_vec();
        readback.unmap();
        Ok(values)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use artifacts::Encoding;

    #[test]
    #[ignore = "requires a discrete GPU"]
    fn gated_batch_keeps_intermediate_rows_on_device() {
        let gpu = Gpu::open().unwrap();
        let matrix = |cols: usize, rows: usize, seed: usize| {
            let bytes = (0..cols * rows)
                .flat_map(|i| (((i * seed % 31) as f32 - 15.0) / 32.0).to_le_bytes())
                .collect();
            Matrix::new(Encoding::F32, cols, rows, bytes).unwrap()
        };
        let gate = matrix(12, 16, 7);
        let up = matrix(12, 16, 3);
        let down = matrix(16, 12, 5);
        let input = (0..36).map(|i| (i as f32 - 16.0) / 8.0).collect::<Vec<_>>();
        let mut hidden = gate.multiply(&input);
        for (v, a) in hidden.iter_mut().zip(up.multiply(&input)) {
            *v = crate::silu(*v) * a;
        }
        let expected = down.multiply(&hidden);
        let actual = gpu
            .expert(
                &gpu.upload(&gate).unwrap(),
                &gpu.upload(&up).unwrap(),
                &gpu.upload(&down).unwrap(),
                &input,
            )
            .unwrap();
        let gate = gpu.upload(&gate).unwrap();
        let up = gpu.upload(&up).unwrap();
        let down = gpu.upload(&down).unwrap();
        let grouped = gpu
            .experts(&[
                ExpertInput {
                    gate: &gate,
                    up: &up,
                    down: &down,
                    x: &input[..12],
                },
                ExpertInput {
                    gate: &gate,
                    up: &up,
                    down: &down,
                    x: &input[12..],
                },
            ])
            .unwrap();
        assert_eq!(actual, grouped);
        assert_eq!(actual.len(), expected.len());
        for (a, b) in actual.iter().zip(expected) {
            assert!((a - b).abs() < 1e-5, "{a} vs {b}");
        }
    }
    #[test]
    #[ignore = "requires a discrete GPU"]
    fn compare_gpu_projections() {
        let gpu = Gpu::open().unwrap();
        println!("Device: {}", gpu.name);
        for (format, size) in [
            (Encoding::Q4_K, 144),
            (Encoding::Q6_K, 210),
            (Encoding::F32, 1024),
            (Encoding::F16, 512),
        ] {
            let mut packed: Vec<u8> = (0..size * 3 * 17).map(|i| (i * 37) as u8).collect();
            for block in packed.chunks_exact_mut(size) {
                match format {
                    Encoding::Q4_K => block[..4].copy_from_slice(&[0, 48, 0, 40]),
                    Encoding::Q6_K => block[208..].copy_from_slice(&[0, 40]),
                    Encoding::F32 => block
                        .chunks_exact_mut(4)
                        .for_each(|x| x.copy_from_slice(&0.25f32.to_le_bytes())),
                    _ => block
                        .chunks_exact_mut(2)
                        .for_each(|x| x.copy_from_slice(&[0, 48])),
                }
            }
            let m = Matrix::new(format, 768, 17, packed).unwrap();
            let resident = gpu.upload(&m).unwrap();
            for count in [1, 3] {
                let x: Vec<_> = (0..768 * count).map(|i| (i % 7) as f32 / 8.).collect();
                assert_eq!(
                    m.multiply(&x),
                    gpu.multiply(&resident, &x).unwrap(),
                    "{}",
                    format.name
                );
            }
        }
    }
}
