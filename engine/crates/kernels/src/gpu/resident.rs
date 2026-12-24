//! Work with weights that stay on the device, recorded into as few submissions as possible.
//!
//! The streaming path in the parent module uploads single experts and reads every result back.
//! Here a table has slots for the experts of a layer, a list of jobs picks the slots, and results
//! stay on the device for the next step. Every shader takes several tokens at once.

use artifacts::Encoding;
use contracts::{EngineError, Result};
use std::{
    borrow::Cow,
    cell::RefCell,
    collections::HashMap,
    time::{Duration, Instant},
};
pub use wgpu::Buffer;
use wgpu::{BufferUsages as Usage, Features};

use super::{UPLOAD_BATCH, failure, monitor::Monitor};
use crate::GpuStats;

/// Words of one Q6_K block on the device. The file's 210 bytes are widened to 212.
const Q6_K_WORDS: usize = 53;
/// Two clock readings of 64 bits.
const CLOCK_BYTES: u64 = 16;
const NUMBERS: Usage = Usage::STORAGE.union(Usage::COPY_DST).union(Usage::COPY_SRC);

pub struct Compute {
    device: wgpu::Device,
    queue: wgpu::Queue,
    /// Layers share their shaders, so a model needs only a few compilations.
    pipelines: RefCell<HashMap<String, wgpu::ComputePipeline>>,
    readback: RefCell<Option<Buffer>>,
    clock: Option<Clock>,
    times: RefCell<GpuStats>,
    monitor: Option<Monitor>,
    pub name: String,
    pub driver: String,
}

/// Two readings of the device's clock: before and after the shaders of one submission.
struct Clock {
    queries: wgpu::QuerySet,
    resolved: Buffer,
    /// Nanoseconds per tick.
    period: f64,
}

/// Slots for matrices of one form, stored one after another.
#[derive(Clone)]
pub struct Table {
    buffer: Buffer,
    encoding: Encoding,
    columns: u32,
    rows: u32,
}

/// A shader with its buffers. The number of tokens or jobs is chosen when it runs.
#[derive(Clone)]
pub struct Step {
    pipeline: wgpu::ComputePipeline,
    group: wgpu::BindGroup,
    groups: u32,
}

/// A step and how many tokens or jobs it handles.
pub type Work<'a> = (&'a Step, u32);

/// One expert to run for one token, as the shaders read it.
#[derive(Clone, Copy, Debug)]
pub struct Job {
    pub slot: u32,
    pub token: u32,
    pub weight: f32,
    /// Where the expert's result goes until the token's results are added up.
    pub place: u32,
}

impl Job {
    pub fn words(self) -> [u32; 4] {
        [self.slot, self.token, self.weight.to_bits(), self.place]
    }
}

impl Table {
    /// Bytes of one block in the file and on the device.
    fn block(encoding: Encoding) -> Result<(u64, u64)> {
        match encoding {
            Encoding::Q4_K => Ok((144, 144)),
            Encoding::Q6_K => Ok((210, Q6_K_WORDS as u64 * 4)),
            Encoding::F32 => Ok((512, 512)),
            _ => Err(EngineError::unsupported("encoding on the device")),
        }
    }

    /// Device bytes of a matrix that takes `bytes` in the file.
    pub fn device_bytes(encoding: Encoding, bytes: u64) -> Result<u64> {
        let (packed, wide) = Self::block(encoding)?;
        Ok(bytes.div_ceil(packed) * wide)
    }

    /// File bytes that may be split off the start of a matrix, `most` or a little less.
    pub fn whole_blocks(encoding: Encoding, most: u64) -> Result<u64> {
        let (packed, _) = Self::block(encoding)?;
        Ok(most / packed * packed)
    }
}

/// Writes weights. It can move to another thread while the shaders compile.
pub struct Uploader {
    device: wgpu::Device,
    queue: wgpu::Queue,
    pending: u64,
}

impl Uploader {
    /// Writes bytes from the file at `offset`, also counted in file bytes, into the table.
    pub fn fill(&mut self, table: &Table, offset: u64, packed: &[u8]) -> Result<()> {
        let (block, wide) = Table::block(table.encoding)?;
        if !offset.is_multiple_of(block) || !(packed.len() as u64).is_multiple_of(block) {
            return Err(EngineError::invalid_request("a part splits a block"));
        }
        let bytes = if table.encoding == Encoding::Q6_K {
            Cow::Owned(widen_q6_k(packed))
        } else {
            Cow::Borrowed(packed)
        };
        let size = bytes.len() as u64;
        if self.pending + size > UPLOAD_BATCH {
            self.flush()?;
        }
        self.queue
            .write_buffer(&table.buffer, offset / block * wide, &bytes);
        self.pending += size;
        Ok(())
    }

    /// Submits the queued copies and waits, so that their host memory is released.
    pub fn flush(&mut self) -> Result<()> {
        if self.pending > 0 {
            self.queue.submit([]);
            self.device.poll(wgpu::PollType::Wait).map_err(failure)?;
            self.pending = 0;
        }
        Ok(())
    }
}

impl Compute {
    /// Opens the discrete GPU through Vulkan. The shaders need 32-lane subgroups.
    pub fn open() -> Result<Self> {
        let instance = wgpu::Instance::new(&wgpu::InstanceDescriptor {
            backends: wgpu::Backends::VULKAN,
            ..Default::default()
        });
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions {
            power_preference: wgpu::PowerPreference::HighPerformance,
            ..Default::default()
        }))
        .map_err(failure)?;
        let info = adapter.get_info();
        let limits = adapter.limits();
        if info.device_type != wgpu::DeviceType::DiscreteGpu
            || !adapter.features().contains(Features::SUBGROUP)
            || (limits.min_subgroup_size, limits.max_subgroup_size) != (32, 32)
        {
            return Err(EngineError::unsupported(
                "the GPU graph needs a discrete GPU with 32-lane subgroups",
            ));
        }
        let timed = adapter.features() & Features::TIMESTAMP_QUERY;
        let (device, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor {
            required_features: Features::SUBGROUP | timed,
            // The defaults cap one binding at 128 MiB, less than a vocabulary matrix.
            required_limits: limits,
            ..Default::default()
        }))
        .map_err(failure)?;
        let clock = (!timed.is_empty()).then(|| Clock {
            queries: device.create_query_set(&wgpu::QuerySetDescriptor {
                label: None,
                ty: wgpu::QueryType::Timestamp,
                count: 2,
            }),
            resolved: device.create_buffer(&wgpu::BufferDescriptor {
                label: None,
                size: CLOCK_BYTES,
                usage: Usage::QUERY_RESOLVE | Usage::COPY_SRC,
                mapped_at_creation: false,
            }),
            period: f64::from(queue.get_timestamp_period()),
        });
        Ok(Self {
            device,
            queue,
            pipelines: RefCell::default(),
            readback: RefCell::default(),
            clock,
            times: RefCell::default(),
            monitor: Monitor::open(&info),
            name: info.name,
            driver: format!("{} {}", info.backend, info.driver_info),
        })
    }

    /// Total and free bytes of the device, other programs included.
    pub fn memory(&self) -> Option<(u64, u64)> {
        self.monitor.as_ref()?.read()
    }

    /// Times of `submit` and `read` since the device was opened.
    pub fn times(&self) -> GpuStats {
        *self.times.borrow()
    }

    pub fn uploader(&self) -> Uploader {
        Uploader {
            device: self.device.clone(),
            queue: self.queue.clone(),
            pending: 0,
        }
    }

    /// Reserves space for `count` matrices.
    pub fn table(&self, encoding: Encoding, [columns, rows, count]: [usize; 3]) -> Result<Table> {
        let (_, wide) = Table::block(encoding)?;
        let values = block_values(encoding) as usize;
        if columns == 0 || !columns.is_multiple_of(values) || rows == 0 || !rows.is_multiple_of(4) {
            return Err(EngineError::unsupported("matrix shape on the device"));
        }
        let size = (columns / values * rows * count) as u64 * wide;
        if size > u64::from(self.device.limits().max_storage_buffer_binding_size) {
            return Err(EngineError::unsupported("matrix exceeds device limits"));
        }
        Ok(Table {
            buffer: self.buffer(size, Usage::STORAGE | Usage::COPY_DST)?,
            encoding,
            columns: columns as u32,
            rows: rows as u32,
        })
    }

    fn buffer(&self, size: u64, usage: Usage) -> Result<Buffer> {
        self.device.push_error_scope(wgpu::ErrorFilter::OutOfMemory);
        let buffer = self.device.create_buffer(&wgpu::BufferDescriptor {
            label: None,
            size,
            usage,
            mapped_at_creation: false,
        });
        match pollster::block_on(self.device.pop_error_scope()) {
            Some(error) => Err(EngineError::new(
                contracts::ErrorCode::DoesNotFit,
                format!("GPU memory: {error}"),
            )),
            None => Ok(buffer),
        }
    }

    /// Working space for `count` numbers. It starts as zeros.
    pub fn numbers(&self, count: usize) -> Result<Buffer> {
        self.buffer(count as u64 * 4, NUMBERS)
    }

    pub fn values(&self, values: &[f32]) -> Result<Buffer> {
        let buffer = self.numbers(values.len())?;
        self.write(&buffer, values);
        Ok(buffer)
    }

    /// Four numbers every shader can read: tokens in this step, tokens before it, two unused.
    pub fn uniform(&self) -> Result<Buffer> {
        self.buffer(16, Usage::UNIFORM | Usage::COPY_DST)
    }

    /// Takes effect at the next submission.
    pub fn write<T: bytemuck::Pod>(&self, buffer: &Buffer, values: &[T]) {
        self.queue
            .write_buffer(buffer, 0, bytemuck::cast_slice(values));
    }

    /// `y = a x` for each token, added to `y` if `add` is set.
    pub fn plain(
        &self,
        label: &'static str,
        a: &Table,
        x: &Buffer,
        y: &Buffer,
        add: bool,
    ) -> Result<Step> {
        let source = source(
            a.encoding,
            &["a"],
            &[include_str!("shaders/plain_entry.wgsl")],
        );
        let add = [("ADD", f64::from(u8::from(add)))];
        self.product(label, &source, a, &add, &[&a.buffer, x, y])
    }

    /// `silu(a x) * (b x)` for each job.
    pub fn gated(
        &self,
        label: &'static str,
        [a, b]: [&Table; 2],
        x: &Buffer,
        y: &Buffer,
        jobs: &Buffer,
    ) -> Result<Step> {
        if (a.encoding, a.columns, a.rows) != (b.encoding, b.columns, b.rows) {
            return Err(EngineError::unsupported("gate and up differ in form"));
        }
        let entry = [
            include_str!("shaders/jobs.wgsl"),
            include_str!("shaders/gated_entry.wgsl"),
        ];
        let source = source(a.encoding, &["a", "b"], &entry);
        self.product(label, &source, a, &[], &[&a.buffer, x, y, jobs, &b.buffer])
    }

    /// Adds each token's `ranks` weighted expert results to `y`.
    pub fn routed(
        &self,
        label: &'static str,
        a: &Table,
        x: &Buffer,
        y: &Buffer,
        jobs: &Buffer,
        ranks: usize,
    ) -> Result<Step> {
        let entry = [
            include_str!("shaders/jobs.wgsl"),
            include_str!("shaders/routed_entry.wgsl"),
        ];
        let source = source(a.encoding, &["a"], &entry);
        let ranks = [("RANKS", ranks as f64)];
        self.product(label, &source, a, &ranks, &[&a.buffer, x, y, jobs])
    }

    /// One weighted expert result per job, for tokens whose experts do not run together.
    pub fn single(
        &self,
        label: &'static str,
        a: &Table,
        x: &Buffer,
        y: &Buffer,
        jobs: &Buffer,
    ) -> Result<Step> {
        let entry = [
            include_str!("shaders/jobs.wgsl"),
            include_str!("shaders/single_entry.wgsl"),
        ];
        let source = source(a.encoding, &["a"], &entry);
        self.product(label, &source, a, &[], &[&a.buffer, x, y, jobs])
    }

    fn product(
        &self,
        label: &'static str,
        source: &str,
        a: &Table,
        more: &[(&str, f64)],
        buffers: &[&Buffer],
    ) -> Result<Step> {
        let mut constants = vec![
            ("BLOCKS", f64::from(a.columns / block_values(a.encoding))),
            ("ROWS", f64::from(a.rows)),
        ];
        constants.extend_from_slice(more);
        self.step(label, source, &constants, buffers, a.rows / 4)
    }

    /// Compiles `source` and binds `buffers` in order. `groups` is the work for one token.
    pub fn step(
        &self,
        label: &'static str,
        source: &str,
        constants: &[(&str, f64)],
        buffers: &[&Buffer],
        groups: u32,
    ) -> Result<Step> {
        if groups > self.device.limits().max_compute_workgroups_per_dimension {
            return Err(EngineError::unsupported("dispatch exceeds device limits"));
        }
        self.device.push_error_scope(wgpu::ErrorFilter::Validation);
        let key = format!("{constants:?}{source}");
        let pipeline = self
            .pipelines
            .borrow_mut()
            .entry(key)
            .or_insert_with(|| self.compile(label, source, constants))
            .clone();
        let entries: Vec<_> = buffers
            .iter()
            .enumerate()
            .map(|(binding, buffer)| wgpu::BindGroupEntry {
                binding: binding as u32,
                resource: buffer.as_entire_binding(),
            })
            .collect();
        let group = self.device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some(label),
            layout: &pipeline.get_bind_group_layout(0),
            entries: &entries,
        });
        if let Some(error) = pollster::block_on(self.device.pop_error_scope()) {
            return Err(failure(error));
        }
        Ok(Step {
            pipeline,
            group,
            groups,
        })
    }

    fn compile(
        &self,
        label: &str,
        source: &str,
        constants: &[(&str, f64)],
    ) -> wgpu::ComputePipeline {
        let module = self
            .device
            .create_shader_module(wgpu::ShaderModuleDescriptor {
                label: Some(label),
                source: wgpu::ShaderSource::Wgsl(source.into()),
            });
        self.device
            .create_compute_pipeline(&wgpu::ComputePipelineDescriptor {
                label: Some(label),
                layout: None,
                module: &module,
                entry_point: Some("main"),
                compilation_options: wgpu::PipelineCompilationOptions {
                    constants,
                    ..Default::default()
                },
                cache: None,
            })
    }

    /// Runs the steps in order in one submission without waiting for them.
    pub fn submit(&self, work: &[Work]) {
        let started = Instant::now();
        let mut encoder = self.device.create_command_encoder(&Default::default());
        record(&mut encoder, work, None);
        self.queue.submit([encoder.finish()]);
        self.times.borrow_mut().submit += started.elapsed();
    }

    /// Like `submit`, then waits and fills `values` from the start of `result`.
    pub fn read(&self, work: &[Work], result: &Buffer, values: &mut [f32]) -> Result<()> {
        let started = Instant::now();
        let bytes = size_of_val(values) as u64;
        // The clock's readings follow the result, at a multiple of their size.
        let clock_at = bytes.next_multiple_of(8);
        let all = clock_at + CLOCK_BYTES;
        let mut kept = self.readback.borrow_mut();
        if kept.as_ref().is_none_or(|buffer| buffer.size() < all) {
            *kept = Some(self.buffer(all, Usage::MAP_READ | Usage::COPY_DST)?);
        }
        let readback = kept.as_ref().expect("made above");
        let mut encoder = self.device.create_command_encoder(&Default::default());
        record(&mut encoder, work, self.clock.as_ref());
        encoder.copy_buffer_to_buffer(result, 0, readback, 0, bytes);
        if let Some(clock) = &self.clock {
            encoder.resolve_query_set(&clock.queries, 0..2, &clock.resolved, 0);
            encoder.copy_buffer_to_buffer(&clock.resolved, 0, readback, clock_at, CLOCK_BYTES);
        }
        self.queue.submit([encoder.finish()]);
        let submitted = Instant::now();
        let (sender, receiver) = std::sync::mpsc::channel();
        readback
            .slice(..all)
            .map_async(wgpu::MapMode::Read, move |result| {
                let _ = sender.send(result);
            });
        self.device.poll(wgpu::PollType::Wait).map_err(failure)?;
        receiver.recv().map_err(failure)?.map_err(failure)?;
        let mut times = self.times.borrow_mut();
        times.submit += submitted - started;
        times.wait += submitted.elapsed();
        {
            let mapped = readback.slice(..all).get_mapped_range();
            bytemuck::cast_slice_mut(values).copy_from_slice(&mapped[..bytes as usize]);
            if let Some(clock) = &self.clock {
                let ticks: [u64; 2] = bytemuck::pod_read_unaligned(&mapped[clock_at as usize..]);
                let ticks = ticks[1].saturating_sub(ticks[0]);
                times.shaders += Duration::from_nanos((ticks as f64 * clock.period) as u64);
            }
        }
        readback.unmap();
        Ok(())
    }
}

fn record(encoder: &mut wgpu::CommandEncoder, work: &[Work], clock: Option<&Clock>) {
    let mut pass = encoder.begin_compute_pass(&wgpu::ComputePassDescriptor {
        label: None,
        timestamp_writes: clock.map(|clock| wgpu::ComputePassTimestampWrites {
            query_set: &clock.queries,
            beginning_of_pass_write_index: Some(0),
            end_of_pass_write_index: Some(1),
        }),
    });
    for (step, count) in work {
        pass.set_pipeline(&step.pipeline);
        pass.set_bind_group(0, &step.group, &[]);
        pass.dispatch_workgroups(step.groups, *count, 1);
    }
}

fn block_values(encoding: Encoding) -> u32 {
    // Single numbers are handled in groups of 128, four for each lane.
    if encoding == Encoding::F32 { 128 } else { 256 }
}

fn source(encoding: Encoding, names: &[&str], entry: &[&str]) -> String {
    let (format, term) = match encoding {
        Encoding::Q4_K => (
            include_str!("shaders/q4_k.wgsl"),
            include_str!("shaders/q4_k_term.wgsl"),
        ),
        Encoding::Q6_K => (
            include_str!("shaders/q6_k.wgsl"),
            include_str!("shaders/q6_k_term.wgsl"),
        ),
        _ => (
            include_str!("shaders/f32.wgsl"),
            include_str!("shaders/f32_term.wgsl"),
        ),
    };
    let mut source = [include_str!("shaders/product.wgsl"), format].concat();
    for name in names {
        source.push_str(&term.replace("NAME", name));
    }
    source.extend(entry.iter().copied());
    source
}

/// Pads each 210-byte block to whole words and unpacks its block scale. Nothing is lost.
fn widen_q6_k(packed: &[u8]) -> Vec<u8> {
    let mut wide = Vec::with_capacity(packed.len() / 210 * Q6_K_WORDS * 4);
    for block in packed.chunks_exact(210) {
        wide.extend_from_slice(&block[..208]);
        let mut scale = [0.0];
        crate::decoder(Encoding::F16).expect("F16 is supported")(&block[208..], &mut scale);
        wide.extend_from_slice(&scale[0].to_le_bytes());
    }
    wide
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Matrix, dot, silu};

    /// Every bit pattern of the weights, with finite block scales of both signs.
    fn packed(encoding: Encoding, blocks: usize, seed: usize) -> Vec<u8> {
        let size = encoding.block_bytes as usize;
        let mut state = seed as u32 | 1;
        let mut bytes: Vec<u8> = (0..blocks * size)
            .map(|_| {
                state = state.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
                (state >> 24) as u8
            })
            .collect();
        for (index, block) in bytes.chunks_exact_mut(size).enumerate() {
            let sign = if index % 3 == 0 { 0x80 } else { 0 };
            match encoding {
                Encoding::Q4_K => block[..4].copy_from_slice(&[index as u8, 0x20 | sign, 7, 0x24]),
                Encoding::Q6_K => block[208..].copy_from_slice(&[index as u8, 0x20 | sign]),
                _ => block.copy_from_slice(&((index % 31) as f32 / 9.0 - 1.5).to_le_bytes()),
            }
        }
        bytes
    }

    fn blocks(encoding: Encoding, columns: usize, rows: usize) -> usize {
        columns * rows / encoding.block_values as usize
    }

    fn load(gpu: &Compute, encoding: Encoding, shape: [usize; 3], bytes: &[u8]) -> Table {
        let table = gpu.table(encoding, shape).unwrap();
        let mut uploader = gpu.uploader();
        // Two parts, so that a wrong offset cannot go unnoticed.
        let half = Table::whole_blocks(encoding, bytes.len() as u64 / 2).unwrap();
        let (first, second) = bytes.split_at(half as usize);
        uploader.fill(&table, half, second).unwrap();
        uploader.fill(&table, 0, first).unwrap();
        uploader.flush().unwrap();
        table
    }

    fn jobs(gpu: &Compute, jobs: &[Job]) -> Buffer {
        let words: Vec<u32> = jobs.iter().flat_map(|job| job.words()).collect();
        let buffer = gpu.numbers(words.len()).unwrap();
        gpu.write(&buffer, &words);
        buffer
    }

    /// The error of a sum grows with the size of its terms, not of its result.
    fn assert_close(matrix: &Matrix, x: &[f32], actual: &[f32], expected: &[f32]) {
        let length = dot(x, x).sqrt();
        for (row, (a, e)) in actual.iter().zip(expected).enumerate() {
            let weights = matrix.row(row % matrix.rows());
            let scale = dot(&weights, &weights).sqrt() * length;
            assert!((a - e).abs() <= 2e-6 * scale, "row {row}: {a} vs {e}");
        }
    }

    fn input(count: usize) -> Vec<f32> {
        (0..count).map(|i| (i as f32 * 0.37).sin()).collect()
    }

    #[test]
    #[ignore = "requires a discrete GPU"]
    fn plain_products_match_the_processor() {
        let gpu = Compute::open().unwrap();
        // 1792 columns are seven blocks, so half of the lanes finish one block early.
        for (encoding, columns) in [
            (Encoding::Q4_K, 2048),
            (Encoding::Q4_K, 1792),
            (Encoding::Q6_K, 2048),
            (Encoding::Q6_K, 1792),
            (Encoding::Q6_K, 256),
            (Encoding::F32, 2048),
        ] {
            let (rows, tokens) = (36, 3);
            let bytes = packed(encoding, blocks(encoding, columns, rows), 5);
            let matrix = Matrix::new(encoding, columns, rows, bytes.clone()).unwrap();
            let table = load(&gpu, encoding, [columns, rows, 1], &bytes);
            let values = input(columns * tokens);
            let x = gpu.values(&values).unwrap();
            let y = gpu.numbers(rows * tokens).unwrap();
            let step = gpu.plain("test", &table, &x, &y, false).unwrap();
            let again = gpu.plain("test", &table, &x, &y, true).unwrap();
            let mut actual = vec![0.0; rows * tokens];
            gpu.read(&[(&step, 3)], &y, &mut actual).unwrap();
            let expected = matrix.multiply(&values);
            for token in 0..tokens {
                let part = token * rows..(token + 1) * rows;
                let x = &values[token * columns..][..columns];
                assert_close(&matrix, x, &actual[part.clone()], &expected[part]);
            }
            let once = actual.clone();
            gpu.read(&[(&again, 2)], &y, &mut actual).unwrap();
            for (row, (now, once)) in actual.iter().zip(&once).enumerate() {
                let times = if row < 2 * rows { 2.0 } else { 1.0 };
                assert_eq!(*now, times * once, "row {row}");
            }
        }
    }

    #[test]
    #[ignore = "requires a discrete GPU"]
    fn experts_run_together_or_apart() {
        let gpu = Compute::open().unwrap();
        let (columns, inner, experts, tokens, used) = (512, 256, 6, 2, 4);
        let chosen = [[5usize, 0, 3, 2], [1, 5, 4, 0]];
        let weights = [[0.4f32, 0.3, 0.2, 0.1], [0.7, 0.1, 0.15, 0.05]];
        // The experts are not in the slots with their own numbers.
        let slot_of = |expert: usize| (expert + 2) % experts;
        let list: Vec<Job> = (0..tokens * used)
            .map(|place| Job {
                slot: slot_of(chosen[place / used][place % used]) as u32,
                token: (place / used) as u32,
                weight: weights[place / used][place % used],
                place: place as u32,
            })
            .collect();
        for down in [Encoding::Q4_K, Encoding::Q6_K] {
            let wide = blocks(Encoding::Q4_K, columns, inner);
            let narrow = blocks(down, inner, columns);
            let gate = packed(Encoding::Q4_K, wide * experts, 11);
            let up = packed(Encoding::Q4_K, wide * experts, 23);
            let last = packed(down, narrow * experts, 31);
            let one = |encoding, shape: [usize; 2], bytes: &[u8], expert: usize| {
                let size = bytes.len() / experts;
                let part = bytes[slot_of(expert) * size..][..size].to_vec();
                Matrix::new(encoding, shape[0], shape[1], part).unwrap()
            };
            let values = input(columns * tokens);
            let mut expected = vec![0.0; columns * tokens];
            for token in 0..tokens {
                let x = &values[token * columns..][..columns];
                for (&id, weight) in chosen[token].iter().zip(weights[token]) {
                    let gate = one(Encoding::Q4_K, [columns, inner], &gate, id).multiply(x);
                    let up = one(Encoding::Q4_K, [columns, inner], &up, id).multiply(x);
                    let part: Vec<f32> = gate.iter().zip(&up).map(|(g, u)| silu(*g) * u).collect();
                    let result = one(down, [inner, columns], &last, id).multiply(&part);
                    let sums = expected[token * columns..].iter_mut();
                    for (sum, value) in sums.zip(result) {
                        *sum += weight * value;
                    }
                }
            }
            let x = gpu.values(&values).unwrap();
            let hidden = gpu.numbers(tokens * used * inner).unwrap();
            let y = gpu.numbers(columns * tokens).unwrap();
            let gate = load(&gpu, Encoding::Q4_K, [columns, inner, experts], &gate);
            let up = load(&gpu, Encoding::Q4_K, [columns, inner, experts], &up);
            let last = load(&gpu, down, [inner, columns, experts], &last);
            let check = |actual: &[f32]| {
                let largest = expected.iter().fold(0f32, |a, v| a.max(v.abs()));
                for (a, e) in actual.iter().zip(&expected) {
                    assert!((a - e).abs() <= 1e-5 * largest, "{a} vs {e} of {largest}");
                }
            };
            let mut actual = vec![0.0; columns * tokens];

            let all = jobs(&gpu, &list);
            let first = gpu.gated("gate", [&gate, &up], &x, &hidden, &all).unwrap();
            let second = gpu.routed("down", &last, &hidden, &y, &all, used).unwrap();
            gpu.read(&[(&first, 8), (&second, 2)], &y, &mut actual)
                .unwrap();
            check(&actual);

            // The same jobs in two parts and in another order.
            let mut mixed = list.clone();
            mixed.rotate_left(3);
            let parts = gpu.numbers(tokens * used * columns).unwrap();
            let y = gpu.numbers(columns * tokens).unwrap();
            for part in mixed.chunks(5) {
                let some = jobs(&gpu, part);
                let count = part.len() as u32;
                let first = gpu.gated("gate", [&gate, &up], &x, &hidden, &some).unwrap();
                let second = gpu.single("down", &last, &hidden, &parts, &some).unwrap();
                gpu.submit(&[(&first, count), (&second, count)]);
            }
            let sum = gpu.combine([&parts, &y], [columns, used]).unwrap();
            gpu.read(&[(&sum, 2)], &y, &mut actual).unwrap();
            check(&actual);
        }
    }

    #[test]
    #[ignore = "requires a discrete GPU"]
    fn unsupported_shapes_are_refused() {
        let gpu = Compute::open().unwrap();
        assert!(gpu.table(Encoding::Q4_K, [100, 4, 1]).is_err());
        assert!(gpu.table(Encoding::Q4_K, [256, 3, 1]).is_err());
        assert!(gpu.table(Encoding::F16, [256, 4, 1]).is_err());
        let table = gpu.table(Encoding::Q6_K, [256, 4, 1]).unwrap();
        assert!(gpu.uploader().fill(&table, 1, &[0; 210]).is_err());
        assert!(gpu.uploader().fill(&table, 0, &[0; 200]).is_err());
    }
}
