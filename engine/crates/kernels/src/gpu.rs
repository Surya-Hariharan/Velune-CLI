//! Optional compute path for packed expert projections and deferred readback.
mod graph;
mod monitor;
pub mod resident;
mod workspace;
use crate::{GpuStats, Matrix};
use contracts::{EngineError, ErrorCode, Result};
use std::{cell::Cell, time::Instant};
use std::{cell::RefCell, collections::HashMap};
use wgpu::util::DeviceExt;
use wgpu::{Buffer, BufferUsages as Usage};
pub use workspace::Pending;
use workspace::Workspace;

/// Maximum packed weight payload queued without a submission.
pub const UPLOAD_BATCH: u64 = 32 << 20;

pub struct Gpu {
    device: wgpu::Device,
    queue: wgpu::Queue,
    pipeline: wgpu::ComputePipeline,
    tiled: wgpu::ComputePipeline,
    pub name: String,
    monitor: Option<monitor::Monitor>,
    stats: Cell<GpuStats>,
    pool: RefCell<Vec<Workspace>>,
    dimensions: RefCell<HashMap<[u32; 4], Buffer>>,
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
        let compile = |entry| {
            device.create_compute_pipeline(&wgpu::ComputePipelineDescriptor {
                label: Some("packed projection"),
                layout: None,
                module: &module,
                entry_point: Some(entry),
                compilation_options: Default::default(),
                cache: None,
            })
        };
        let pipeline = compile("main");
        let tiled = compile("prompt");
        if let Some(err) = pollster::block_on(device.pop_error_scope()) {
            return Err(failure(err));
        }
        Ok(Self {
            device,
            queue,
            pipeline,
            tiled,
            monitor: monitor::Monitor::open(&info),
            // Speeds of different graphics backends must not be compared by accident.
            name: format!("{} ({})", info.name, info.backend),
            stats: Cell::default(),
            pool: RefCell::default(),
            dimensions: RefCell::default(),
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

    /// A CPU prompt can enqueue weights for many layers without any shader
    /// dispatch. Submit those copies explicitly so their staging can retire.
    pub fn flush_uploads(&self) -> Result<()> {
        if self.stats.get().pending_weight_bytes == 0 {
            return Ok(());
        }
        let start = Instant::now();
        self.queue.submit([]);
        self.record(|s| {
            s.submissions += 1;
            s.upload_flushes += 1;
            s.submit += start.elapsed();
        });
        let wait = Instant::now();
        self.device.poll(wgpu::PollType::Wait).map_err(failure)?;
        self.record(|s| {
            s.wait += wait.elapsed();
            s.pending_weight_bytes = 0;
        });
        Ok(())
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
        let size = m.device_bytes();
        if self.stats.get().pending_weight_bytes + size > UPLOAD_BATCH {
            self.flush_uploads()?;
        }
        self.device.push_error_scope(wgpu::ErrorFilter::OutOfMemory);
        let started = Instant::now();
        let weights = if size <= UPLOAD_BATCH {
            self.buffer(bytes, Usage::STORAGE)
        } else {
            self.record(|s| s.buffer_creations += 1);
            self.device.create_buffer(&wgpu::BufferDescriptor {
                label: None,
                size,
                usage: Usage::STORAGE | Usage::COPY_DST,
                mapped_at_creation: false,
            })
        };
        if let Some(err) = pollster::block_on(self.device.pop_error_scope()) {
            return Err(failure(err));
        }
        self.record(|s| s.weight_upload += started.elapsed());
        for (index, part) in bytes.chunks(UPLOAD_BATCH as usize).enumerate() {
            if index != 0 {
                self.flush_uploads()?;
            }
            let start = Instant::now();
            if size > UPLOAD_BATCH {
                let offset = index as u64 * UPLOAD_BATCH;
                let aligned = part.len() / 4 * 4;
                if aligned != 0 {
                    self.queue.write_buffer(&weights, offset, &part[..aligned]);
                }
                if aligned < part.len() {
                    let mut last = [0; 4];
                    last[..part.len() - aligned].copy_from_slice(&part[aligned..]);
                    self.queue
                        .write_buffer(&weights, offset + aligned as u64, &last);
                }
            }
            self.record(|s| {
                s.weight_upload_bytes += part.len() as u64;
                s.weight_upload += start.elapsed();
                s.pending_weight_bytes += part.len().next_multiple_of(4) as u64;
                s.peak_pending_weight_bytes =
                    s.peak_pending_weight_bytes.max(s.pending_weight_bytes);
            });
        }
        Ok(Resident {
            weights,
            shape: [cols as u32, rows as u32, encoding.id, 0],
        })
    }

    pub fn multiply(&self, m: &Resident, x: &[f32]) -> Result<Vec<f32>> {
        let count = self.batch(m, x)?;
        let mut encoder = self.device.create_command_encoder(&Default::default());
        let mut work = self.checkout();
        let len = u64::from(count) * u64::from(m.shape[1]) * 4;
        let slot = &mut work.slots[0];
        let input = self.input(&mut slot.input, x);
        let output = self.reserve(&mut slot.output, len, Usage::STORAGE | Usage::COPY_SRC);
        self.project(&mut encoder, m, input, output, None, count);
        let readback = self.reserve(&mut work.readback, len, Usage::MAP_READ | Usage::COPY_DST);
        encoder.copy_buffer_to_buffer(output, 0, readback, 0, len);
        self.complete(self.submit(encoder, work, len))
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
        self.complete(self.start_experts(jobs)?)
    }

    pub fn start_experts(&self, jobs: &[ExpertInput<'_>]) -> Result<Pending> {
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
        let mut work = self.checkout();
        let mut encoder = self.device.create_command_encoder(&Default::default());
        let readback = self.reserve(&mut work.readback, total, Usage::MAP_READ | Usage::COPY_DST);
        let mut offset = 0;
        for (job, slot) in jobs.iter().zip(&mut work.slots) {
            // Buffers can be larger than this batch. Dispatch and copy exactly the live rows.
            let count = job.rows() as u32;
            let len = std::mem::size_of_val(job.x) as u64;
            let input = self.input(&mut slot.input, job.x);
            let hidden = self.reserve(
                &mut slot.hidden,
                u64::from(count) * u64::from(job.gate.shape[1]) * 4,
                Usage::STORAGE,
            );
            let output = self.reserve(&mut slot.output, len, Usage::STORAGE | Usage::COPY_SRC);
            self.project(&mut encoder, job.gate, input, hidden, Some(job.up), count);
            self.project(&mut encoder, job.down, hidden, output, None, count);
            encoder.copy_buffer_to_buffer(output, 0, readback, offset, len);
            offset += len;
        }
        Ok(self.submit(encoder, work, total))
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

    fn project(
        &self,
        encoder: &mut wgpu::CommandEncoder,
        m: &Resident,
        input: &Buffer,
        output: &Buffer,
        up: Option<&Resident>,
        count: u32,
    ) {
        let mut dimensions = m.shape;
        // Zero denotes a plain projection. Encoding zero is a valid F32 matrix.
        dimensions[3] = up.map_or(0, |matrix| matrix.shape[2] + 1);
        // The high bits encode only the last tile size. The uniform cache
        // need not grow with every distinct prompt length.
        let (pipeline, groups) = if count >= 4 {
            dimensions[3] |= (count % 4) << 16;
            (&self.tiled, count.div_ceil(4))
        } else {
            (&self.pipeline, count)
        };
        let shape = self.dimensions(dimensions);
        let buffers = [&m.weights, input, output, &shape, &up.unwrap_or(m).weights];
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
            layout: &pipeline.get_bind_group_layout(0),
            entries: &entries,
        });
        let mut pass = encoder.begin_compute_pass(&Default::default());
        pass.set_pipeline(pipeline);
        pass.set_bind_group(0, &group, &[]);
        pass.dispatch_workgroups(m.shape[1], groups, 1);
    }

    fn submit(&self, encoder: wgpu::CommandEncoder, work: Workspace, len: u64) -> Pending {
        let start = Instant::now();
        self.queue.submit([encoder.finish()]);
        self.record(|s| s.pending_weight_bytes = 0);
        self.record(|s| {
            s.submissions += 1;
            s.submit += start.elapsed();
            s.readback_bytes += len;
        });
        let (tx, rx) = std::sync::mpsc::channel();
        work.readback
            .as_ref()
            .unwrap()
            .slice(..len)
            .map_async(wgpu::MapMode::Read, move |r| {
                let _ = tx.send(r);
            });
        Pending {
            owner: self.device.clone(),
            work,
            len,
            rx,
        }
    }

    pub fn complete(&self, pending: Pending) -> Result<Vec<f32>> {
        if self.device != pending.owner {
            return Err(EngineError::invalid_request(
                "GPU completion belongs to another device",
            ));
        }
        let wait = Instant::now();
        self.device.poll(wgpu::PollType::Wait).map_err(failure)?;
        pending.rx.recv().map_err(failure)?.map_err(failure)?;
        self.record(|s| s.wait += wait.elapsed());
        let readback = pending.work.readback.as_ref().unwrap();
        let values =
            bytemuck::cast_slice::<u8, f32>(&readback.slice(..pending.len).get_mapped_range())
                .to_vec();
        readback.unmap();
        self.recycle(pending.work);
        Ok(values)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use artifacts::Encoding;

    #[test]
    #[ignore = "requires a discrete GPU"]
    fn oversized_upload_preserves_unaligned_final_half() {
        let gpu = Gpu::open().unwrap();
        let n = 4097;
        let mut bytes = vec![0; n * n * 2];
        bytes[n * n * 2 - 2..].copy_from_slice(&0x3c00u16.to_le_bytes());
        let matrix = Matrix::new(Encoding::F16, n, n, bytes).unwrap();
        let resident = gpu.upload(&matrix).unwrap();
        assert_eq!(gpu.stats().peak_pending_weight_bytes, UPLOAD_BATCH);
        assert_eq!(gpu.stats().upload_flushes, 1);
        let output = gpu.multiply(&resident, &vec![1.0; n]).unwrap();
        assert_eq!(output[n - 1], 1.0);
        assert!(output[..n - 1].iter().all(|v| *v == 0.0));
        assert_eq!(gpu.stats().pending_weight_bytes, 0);
    }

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
        // Grow slot zero once, then shrink the live range without reallocating.
        assert_eq!(gpu.expert(&gate, &up, &down, &input).unwrap(), actual);
        let before = gpu.stats().buffer_creations;
        assert_eq!(
            gpu.expert(&gate, &up, &down, &input[..12]).unwrap(),
            actual[..12]
        );
        assert_eq!(gpu.stats().buffer_creations, before);
        let first = gpu
            .start_experts(&[ExpertInput {
                gate: &gate,
                up: &up,
                down: &down,
                x: &input[..12],
            }])
            .unwrap();
        let second = gpu
            .start_experts(&[ExpertInput {
                gate: &gate,
                up: &up,
                down: &down,
                x: &input[12..],
            }])
            .unwrap();
        assert_eq!(gpu.complete(second).unwrap(), actual[12..]);
        assert_eq!(gpu.complete(first).unwrap(), actual[..12]);
        assert!(gpu.pooled_bytes() > 0);
        assert_eq!(actual.len(), expected.len());
        for (a, b) in actual.iter().zip(expected) {
            assert!((a - b).abs() < 1e-5, "{a} vs {b}");
        }
    }
    #[test]
    #[ignore = "requires a discrete GPU"]
    fn paired_projections_read_each_weights_encoding() {
        let gpu = Gpu::open().unwrap();
        let mut low = vec![0x55; 144 * 4];
        for block in low.chunks_exact_mut(144) {
            block[..4].copy_from_slice(&[0, 32, 0, 0]);
        }
        let mut high = vec![0x91; 210 * 4];
        for block in high.chunks_exact_mut(210) {
            block[208..].copy_from_slice(&[0, 24]);
        }
        let gate = Matrix::new(Encoding::Q4_K, 256, 4, low).unwrap();
        let up = Matrix::new(Encoding::Q6_K, 256, 4, high).unwrap();
        let down = Matrix::new(
            Encoding::F32,
            4,
            256,
            [0.125_f32.to_le_bytes()]
                .repeat(4 * 256)
                .into_iter()
                .flatten()
                .collect(),
        )
        .unwrap();
        for rows in [1, 3, 4, 5, 6, 7, 8, 255, 256] {
            let x = (0..256 * rows)
                .map(|n| (n % 7) as f32 / 128.)
                .collect::<Vec<_>>();
            let expected = down.multiply(&gate.gated(&up, &x));
            let actual = gpu
                .expert(
                    &gpu.upload(&gate).unwrap(),
                    &gpu.upload(&up).unwrap(),
                    &gpu.upload(&down).unwrap(),
                    &x,
                )
                .unwrap();
            assert_eq!(actual.len(), expected.len());
            assert!(
                actual
                    .iter()
                    .zip(&expected)
                    .all(|(a, b)| (a - b).abs() <= 1e-4 * (1. + b.abs()))
            );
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
