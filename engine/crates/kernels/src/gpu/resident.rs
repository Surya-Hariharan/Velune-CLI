//! Work with weights that stay on the device, recorded into as few submissions as possible.
//!
//! The streaming path in the parent module uploads single experts and reads every result back.
//! Here a table has slots for the experts of a layer, a list of jobs picks the slots, and results
//! stay on the device for the next step. Every shader takes several tokens at once.

use artifacts::Encoding;
use contracts::{EngineError, Result};
use std::{
    borrow::Cow,
    cell::{Cell, RefCell},
    collections::HashMap,
    sync::{Arc, Weak, mpsc},
    thread::JoinHandle,
    time::{Duration, Instant},
};
pub use wgpu::Buffer;
use wgpu::{BufferUsages as Usage, Features};

use super::{UPLOAD_BATCH, failure, monitor::Monitor};
use crate::GpuStats;

/// Words of one Q6_K block on the device. The file's 210 bytes are widened to 212.
const Q6_K_WORDS: usize = 53;
/// Two timestamps per consecutive group of related steps, drained at each read.
const MAX_PAIRS: usize = 1024;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Stage {
    Matrix,
    Attention,
    Routing,
    Other,
    All,
    Download,
}

impl Stage {
    fn from_label(label: &str) -> Self {
        match label {
            "router" | "route" => Self::Routing,
            "attend" | "heads" | "store" => Self::Attention,
            "norm" | "conv" | "combine" | "awake" => Self::Other,
            _ => Self::Matrix,
        }
    }
}
/// Between two pieces of work of `Awake`. With 2 ms, the card slowed down all the same.
const PAUSE: Duration = Duration::from_micros(500);
const NUMBERS: Usage = Usage::STORAGE.union(Usage::COPY_DST).union(Usage::COPY_SRC);

pub struct Compute {
    device: wgpu::Device,
    queue: wgpu::Queue,
    /// Layers share their shaders, so a model needs only a few compilations.
    pipelines: RefCell<HashMap<String, wgpu::ComputePipeline>>,
    readback: RefCell<Option<Buffer>>,
    clock: Option<Clock>,
    allocated: Cell<u64>,
    times: RefCell<GpuStats>,
    monitor: Option<Monitor>,
    pub name: String,
    pub driver: String,
}

/// Pending timestamp pairs are resolved together with the next result.
struct Clock {
    queries: wgpu::QuerySet,
    detailed: bool,
    pending: RefCell<Vec<Stage>>,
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
    stage: Stage,
    pipeline: wgpu::ComputePipeline,
    group: wgpu::BindGroup,
    /// Workgroups for each `share` of tokens or jobs.
    groups: u32,
    share: u32,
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

impl Step {
    /// One workgroup in the second direction handles `share` tokens or jobs.
    pub(super) fn shared_by(self, share: u32) -> Self {
        Self { share, ..self }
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

    /// Call this after [`Compute::read`] on the same thread. It also sent the queued copies and
    /// waited for them, so `flush` has nothing left to do.
    pub fn released(&mut self) {
        self.pending = 0;
    }
}

/// Keeps the card from slowing down while the host waits for a drive.
///
/// After about ten seconds of light work, a laptop card lowered its clock from 2,500 to 350 MHz. The
/// short work of each layer then took several times as long. A little work in between prevents that.
pub struct Awake {
    requests: Option<mpsc::Sender<Weak<()>>>,
    thread: Option<JoinHandle<()>>,
}

impl Awake {
    /// Keeps the card awake while `wait` runs.
    pub fn during<T>(&self, wait: impl FnOnce() -> T) -> T {
        let running = Arc::new(());
        if let Some(requests) = &self.requests {
            // If the thread is gone, the card is only slower.
            let _ = requests.send(Arc::downgrade(&running));
        }
        wait()
    }
}

impl Drop for Awake {
    /// The thread has a share of the device, so it must end first.
    fn drop(&mut self) {
        self.requests = None;
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

impl Compute {
    fn adapters() -> Vec<wgpu::Adapter> {
        wgpu::Instance::new(&wgpu::InstanceDescriptor {
            backends: wgpu::Backends::VULKAN,
            ..Default::default()
        })
        .enumerate_adapters(wgpu::Backends::VULKAN)
    }

    fn compatible(adapter: &wgpu::Adapter) -> bool {
        let info = adapter.get_info();
        let limits = adapter.limits();
        info.device_type == wgpu::DeviceType::DiscreteGpu
            && (info.vendor == 0x10de || (cfg!(target_os = "linux") && info.vendor == 0x1002))
            && adapter.features().contains(Features::SUBGROUP)
            && (limits.min_subgroup_size, limits.max_subgroup_size) == (32, 32)
    }

    /// Inventory only. No device, pipeline or model is created.
    pub fn inventory() -> Vec<(String, bool)> {
        Self::adapters()
            .iter()
            .map(|a| (a.get_info().name, Self::compatible(a)))
            .collect()
    }

    /// Prefer a compatible card with the most free memory, even on mixed systems.
    pub fn open() -> Result<Self> {
        let (adapter, monitor, _) = Self::adapters()
            .into_iter()
            .filter(Self::compatible)
            .filter_map(|a| {
                let monitor = Monitor::open(&a.get_info())?;
                let (_, free) = monitor.read()?;
                Some((a, monitor, free))
            })
            .max_by_key(|(_, _, free)| *free)
            .ok_or_else(|| {
                EngineError::unsupported(
                    "no compatible monitored discrete Vulkan GPU with 32-lane subgroups",
                )
            })?;
        let info = adapter.get_info();
        let limits = adapter.limits();
        let detailed = std::env::var_os("VELUNE_GPU_PROFILE").is_some_and(|v| v == "1");
        let timed = if detailed {
            let required = Features::TIMESTAMP_QUERY | Features::TIMESTAMP_QUERY_INSIDE_ENCODERS;
            if !adapter.features().contains(required) {
                return Err(EngineError::unsupported(
                    "GPU profiling needs encoder timestamps",
                ));
            }
            required
        } else {
            adapter.features() & Features::TIMESTAMP_QUERY
        };
        let (device, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor {
            required_features: Features::SUBGROUP | timed,
            // The defaults cap one binding at 128 MiB, less than a vocabulary matrix.
            required_limits: limits,
            // Otherwise buffers under 32 MiB, such as tables of a few experts, are rounded up a lot.
            memory_hints: wgpu::MemoryHints::MemoryUsage,
            ..Default::default()
        }))
        .map_err(|error| EngineError::unsupported(format!("the GPU does not start: {error}")))?;
        let pairs = if detailed { MAX_PAIRS } else { 1 };
        let clock = (!timed.is_empty()).then(|| Clock {
            detailed,
            pending: RefCell::default(),
            queries: device.create_query_set(&wgpu::QuerySetDescriptor {
                label: None,
                ty: wgpu::QueryType::Timestamp,
                count: pairs as u32 * 2,
            }),
            resolved: device.create_buffer(&wgpu::BufferDescriptor {
                label: None,
                size: pairs as u64 * 16,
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
            allocated: Cell::new(clock.as_ref().map_or(0, |c| c.resolved.size())),
            clock,
            times: RefCell::new(GpuStats {
                detailed,
                ..Default::default()
            }),
            monitor: Some(monitor),
            name: info.name,
            driver: format!("{} {}", info.backend, info.driver_info),
        })
    }

    pub fn memory_source(&self) -> Option<&'static str> {
        self.monitor.as_ref().map(Monitor::source)
    }

    /// Device-wide GPU busy percentage over the driver's sampling window.
    pub fn utilization(&self) -> Option<u32> {
        self.monitor.as_ref()?.utilization()
    }

    /// Temperature in degrees Celsius on the same adapter used for memory readings.
    pub fn temperature(&self) -> Option<u32> {
        self.monitor.as_ref()?.temperature()
    }

    /// Total and free bytes of the device, other programs included.
    pub fn memory(&self) -> Option<(u64, u64)> {
        self.monitor.as_ref()?.read()
    }

    /// Times of `submit` and `read` since the device was opened.
    pub fn times(&self) -> GpuStats {
        *self.times.borrow()
    }

    /// Requested buffer sizes, excluding driver allocations and upload staging.
    pub fn buffer_bytes(&self) -> u64 {
        self.allocated.get()
    }

    pub fn uploader(&self) -> Uploader {
        Uploader {
            device: self.device.clone(),
            queue: self.queue.clone(),
            pending: 0,
        }
    }

    pub fn awake(&self) -> Result<Awake> {
        let y = self.numbers(4096)?;
        let step = self.step("awake", include_str!("shaders/awake.wgsl"), &[], &[&y], 64)?;
        let (device, queue) = (self.device.clone(), self.queue.clone());
        let (requests, received) = mpsc::channel::<Weak<()>>();
        let thread = std::thread::spawn(move || {
            for running in received {
                std::thread::sleep(PAUSE);
                while running.strong_count() > 0 {
                    let mut encoder = device.create_command_encoder(&Default::default());
                    record(&mut encoder, &[(&step, 1)], None);
                    queue.submit([encoder.finish()]);
                    std::thread::sleep(PAUSE);
                }
            }
        });
        Ok(Awake {
            requests: Some(requests),
            thread: Some(thread),
        })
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
            None => {
                self.allocated.set(self.allocated.get() + size);
                Ok(buffer)
            }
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
        let start = Instant::now();
        self.queue
            .write_buffer(buffer, 0, bytemuck::cast_slice(values));
        let mut times = self.times.borrow_mut();
        times.write_time += start.elapsed();
        times.write_bytes += size_of_val(values) as u64;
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

    /// The two products above for eight jobs at once: `gated` with two matrices, otherwise
    /// `y[place] = weight * a x` with one. Eight jobs in a row must have the same slot. `gated` writes
    /// its results in the order of the jobs, and `x` of the other product is in that order.
    pub fn eight(
        &self,
        label: &'static str,
        matrices: &[&Table],
        [x, y, jobs]: [&Buffer; 3],
        add: bool,
    ) -> Result<Step> {
        let a = matrices[0];
        let gated = matrices.len() == 2;
        let rows = if gated { 4 } else { 8 };
        let same = |b: &&Table| (a.encoding, a.columns, a.rows) == (b.encoding, b.columns, b.rows);
        if !matrices.iter().all(same) || !a.rows.is_multiple_of(rows) {
            return Err(EngineError::unsupported("matrix shape for a prompt"));
        }
        let source = eight_source(a.encoding, gated);
        let constants = [
            ("BLOCKS", f64::from(a.columns / block_values(a.encoding))),
            ("ROWS", f64::from(a.rows)),
            ("ADD", f64::from(u8::from(add))),
        ];
        let constants = &constants[..if gated { 2 } else { 3 }];
        let mut buffers = vec![&a.buffer, x, y, jobs];
        buffers.extend(matrices[1..].iter().map(|b| &b.buffer));
        let step = self.step(label, &source, constants, &buffers, a.rows / rows)?;
        Ok(step.shared_by(8))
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
            stage: Stage::from_label(label),
            pipeline,
            group,
            groups,
            share: 1,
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

    /// Copies whole buffers after the submissions so far.
    pub fn copy<'a>(&self, pairs: impl Iterator<Item = [&'a Buffer; 2]>) {
        let mut encoder = self.device.create_command_encoder(&Default::default());
        for [from, to] in pairs {
            encoder.copy_buffer_to_buffer(from, 0, to, 0, from.size());
        }
        self.queue.submit([encoder.finish()]);
    }

    /// Runs the steps in order in one submission without waiting for them.
    pub fn submit(&self, work: &[Work]) {
        let started = Instant::now();
        let mut encoder = self.device.create_command_encoder(&Default::default());
        record(
            &mut encoder,
            work,
            self.clock.as_ref().filter(|c| c.detailed),
        );
        self.queue.submit([encoder.finish()]);
        let mut times = self.times.borrow_mut();
        times.submissions += 1;
        times.submit += started.elapsed();
    }

    /// Like `submit`, then waits and fills `values` from the start of `result`.
    pub fn read(&self, work: &[Work], result: &Buffer, values: &mut [f32]) -> Result<()> {
        self.read_all(work, &mut [(result, values)])
    }

    /// The same for several results.
    pub fn read_all(&self, work: &[Work], results: &mut [(&Buffer, &mut [f32])]) -> Result<()> {
        let started = Instant::now();
        let bytes = results
            .iter()
            .map(|(_, values)| size_of_val(*values) as u64);
        let bytes: u64 = bytes.sum();
        // The clock's readings follow the result, at a multiple of their size.
        let clock_at = bytes.next_multiple_of(8);
        let mut encoder = self.device.create_command_encoder(&Default::default());
        record(&mut encoder, work, self.clock.as_ref());
        // Drain the indices now, including on an allocation or mapping failure.
        let mut stages = self
            .clock
            .as_ref()
            .map(|c| std::mem::take(&mut *c.pending.borrow_mut()))
            .unwrap_or_default();
        let download = self.clock.as_ref().filter(|c| c.detailed);
        let index = stages.len() as u32 * 2;
        if download.is_some() {
            if stages.len() >= MAX_PAIRS {
                return Err(EngineError::unsupported(
                    "GPU profile exceeds timestamp capacity",
                ));
            }
            stages.push(Stage::Download);
        }
        let pairs = stages.len();
        let all = clock_at + pairs as u64 * 16;
        let mut kept = self.readback.borrow_mut();
        if kept.as_ref().is_none_or(|buffer| buffer.size() < all) {
            let next = self.buffer(all, Usage::MAP_READ | Usage::COPY_DST)?;
            if let Some(old) = kept.replace(next) {
                self.allocated.set(self.allocated.get() - old.size());
            }
        }
        let readback = kept.as_ref().expect("made above");
        if let Some(clock) = download {
            encoder.write_timestamp(&clock.queries, index);
        }
        let mut at = 0;
        for (result, values) in &*results {
            let bytes = size_of_val(*values) as u64;
            encoder.copy_buffer_to_buffer(result, 0, readback, at, bytes);
            at += bytes;
        }
        if let Some(clock) = download {
            encoder.write_timestamp(&clock.queries, index + 1);
        }
        if let Some(clock) = &self.clock {
            encoder.resolve_query_set(&clock.queries, 0..pairs as u32 * 2, &clock.resolved, 0);
            encoder.copy_buffer_to_buffer(&clock.resolved, 0, readback, clock_at, all - clock_at);
        }
        self.queue.submit([encoder.finish()]);
        let submitted = Instant::now();
        let (sender, receiver) = mpsc::channel();
        readback
            .slice(..all)
            .map_async(wgpu::MapMode::Read, move |result| {
                let _ = sender.send(result);
            });
        self.device.poll(wgpu::PollType::Wait).map_err(failure)?;
        receiver.recv().map_err(failure)?.map_err(failure)?;
        let mut times = self.times.borrow_mut();
        times.submissions += 1;
        times.readbacks += 1;
        times.download_bytes += bytes;
        times.submit += submitted - started;
        times.wait += submitted.elapsed();
        {
            let copying = Instant::now();
            let mapped = readback.slice(..all).get_mapped_range();
            let mut rest = &mapped[..];
            for (_, values) in results {
                let values = bytemuck::cast_slice_mut(values);
                let (own, others) = rest.split_at(values.len());
                values.copy_from_slice(own);
                rest = others;
            }
            times.copy_time += copying.elapsed();
            if let Some(clock) = &self.clock {
                let pairs = mapped[clock_at as usize..].chunks_exact(16);
                for (stage, pair) in stages.drain(..).zip(pairs) {
                    let [start, end]: [u64; 2] = bytemuck::pod_read_unaligned(pair);
                    let ticks = end.saturating_sub(start);
                    let elapsed = Duration::from_nanos((ticks as f64 * clock.period) as u64);
                    if stage == Stage::Download {
                        times.download_time += elapsed;
                        continue;
                    }
                    times.shaders += elapsed;
                    match stage {
                        Stage::Matrix => times.matrix += elapsed,
                        Stage::Attention => times.attention += elapsed,
                        Stage::Routing => times.routing += elapsed,
                        Stage::Other => times.other += elapsed,
                        Stage::All | Stage::Download => (),
                    }
                }
            }
        }
        if let Some(clock) = &self.clock {
            clock.pending.replace(stages);
        }
        readback.unmap();
        Ok(())
    }
}

fn record(encoder: &mut wgpu::CommandEncoder, work: &[Work], clock: Option<&Clock>) {
    // Preserve the normal single pass unless profiling was explicitly requested.
    if clock.is_some_and(|c| c.detailed) {
        for group in work.chunk_by(|a, b| a.0.stage == b.0.stage) {
            record_pass(encoder, group, clock, group[0].0.stage);
        }
    } else {
        record_pass(encoder, work, clock, Stage::All);
    }
}

fn record_pass(
    encoder: &mut wgpu::CommandEncoder,
    work: &[Work],
    clock: Option<&Clock>,
    stage: Stage,
) {
    let mut pass = encoder.begin_compute_pass(&wgpu::ComputePassDescriptor {
        label: None,
        timestamp_writes: clock.and_then(|clock| {
            let mut pending = clock.pending.borrow_mut();
            let index = pending.len() as u32 * 2;
            if pending.len() == MAX_PAIRS {
                return None;
            }
            pending.push(stage);
            Some(wgpu::ComputePassTimestampWrites {
                query_set: &clock.queries,
                beginning_of_pass_write_index: Some(index),
                end_of_pass_write_index: Some(index + 1),
            })
        }),
    });
    for (step, count) in work {
        pass.set_pipeline(&step.pipeline);
        pass.set_bind_group(0, &step.group, &[]);
        pass.dispatch_workgroups(step.groups, count.div_ceil(step.share), 1);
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

fn eight_source(encoding: Encoding, gated: bool) -> String {
    let (format, row) = match encoding {
        Encoding::Q4_K => (
            include_str!("shaders/eight_q4_k.wgsl"),
            include_str!("shaders/eight_q4_k_row.wgsl"),
        ),
        Encoding::Q6_K => (
            include_str!("shaders/eight_q6_k.wgsl"),
            include_str!("shaders/eight_q6_k_row.wgsl"),
        ),
        _ => (
            include_str!("shaders/eight_f32.wgsl"),
            include_str!("shaders/eight_f32_row.wgsl"),
        ),
    };
    let table = |name, place| row.replace("NAME", name).replace("PLACE", place);
    let mut source = format.to_owned() + &table("a", "0");
    let (entry, more) = if gated {
        source += &table("b", "4");
        (include_str!("shaders/eight_gated.wgsl"), "b")
    } else {
        (include_str!("shaders/eight_plain.wgsl"), "a")
    };
    source += include_str!("shaders/eight.wgsl");
    source += entry;
    source
        + &unroll(include_str!("shaders/eight_main.wgsl"), 4)
            .replace("row_MORE", &format!("row_{more}"))
            .replace("weights_MORE", &format!("weights_{more}"))
}

/// Repeats the lines that start with `EACH` for `$` = 0 to `times` - 1.
pub(super) fn unroll(source: &str, times: usize) -> String {
    let mut out = String::new();
    for line in source.lines() {
        match line.trim_start().strip_prefix("EACH ") {
            Some(line) => (0..times).for_each(|i| out += &line.replace('$', &i.to_string())),
            None => out += line,
        }
        out.push('\n');
    }
    out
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
            let (rows, tokens) = (40, 3);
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
    fn eight_tokens_share_a_matrix() {
        let gpu = Compute::open().unwrap();
        for (encoding, columns) in [
            (Encoding::Q4_K, 2048),
            (Encoding::Q4_K, 1792),
            (Encoding::Q6_K, 2048),
            (Encoding::Q6_K, 1792),
            (Encoding::Q6_K, 256),
            (Encoding::F32, 2048),
            (Encoding::F32, 128),
        ] {
            // Two groups. The second is not full, but there is room for all of it.
            let (rows, tokens, room) = (40, 11, 16);
            let bytes = packed(encoding, blocks(encoding, columns, rows), 5);
            let matrix = Matrix::new(encoding, columns, rows, bytes.clone()).unwrap();
            let table = load(&gpu, encoding, [columns, rows, 1], &bytes);
            let values = input(columns * room);
            let x = gpu.values(&values).unwrap();
            let y = gpu.numbers(rows * room).unwrap();
            // The results go to other places than they come from.
            let place = |token: usize| (token + 5) % room;
            let list: Vec<Job> = (0..room)
                .map(|token| Job {
                    slot: 0,
                    token: 99,
                    weight: 1.0 + token as f32,
                    place: place(token) as u32,
                })
                .collect();
            let list = jobs(&gpu, &list);
            let step = |add| gpu.eight("test", &[&table], [&x, &y, &list], add).unwrap();
            let mut actual = vec![0.0; rows * room];
            gpu.read(&[(&step(false), tokens as u32)], &y, &mut actual)
                .unwrap();
            let mut expected = matrix.multiply(&values);
            for (token, result) in expected.chunks_exact_mut(rows).enumerate() {
                let x: Vec<f32> = values[token * columns..][..columns]
                    .iter()
                    .map(|x| x * (1.0 + token as f32))
                    .collect();
                result.iter_mut().for_each(|r| *r *= 1.0 + token as f32);
                assert_close(&matrix, &x, &actual[place(token) * rows..][..rows], result);
            }
            let once = actual.clone();
            gpu.read(&[(&step(true), 1)], &y, &mut actual).unwrap();
            for token in 0..room {
                let times = if token < 8 { 2.0 } else { 1.0 };
                for row in place(token) * rows..(place(token) + 1) * rows {
                    assert_eq!(actual[row], times * once[row], "token {token}");
                }
            }
        }
    }

    #[test]
    #[ignore = "requires a discrete GPU"]
    fn keeping_the_card_awake_ends_with_the_wait() {
        let gpu = Compute::open().unwrap();
        let awake = gpu.awake().unwrap();
        for wait in [0, 5, 0] {
            let answer = awake.during(|| {
                std::thread::sleep(Duration::from_millis(wait));
                7
            });
            assert_eq!(answer, 7);
        }
        // This waits for the thread, which would go on forever if it missed the end.
        drop(awake);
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

            // The same jobs by slot, eight for each. The last one of a slot fills the empty places.
            let mut sorted = Vec::new();
            for slot in 0..experts as u32 {
                let same: Vec<Job> = list.iter().filter(|j| j.slot == slot).copied().collect();
                if let Some(last) = same.last() {
                    sorted.extend((0..8).map(|i| *same.get(i).unwrap_or(last)));
                }
            }
            let parts = gpu.numbers(tokens * used * columns).unwrap();
            let hidden = gpu.numbers(16 * inner).unwrap();
            let y = gpu.numbers(columns * tokens).unwrap();
            for part in sorted.chunks(16) {
                let some = jobs(&gpu, part);
                let count = part.len() as u32;
                let first = gpu
                    .eight("gate", &[&gate, &up], [&x, &hidden, &some], false)
                    .unwrap();
                let second = gpu
                    .eight("down", &[&last], [&hidden, &parts, &some], false)
                    .unwrap();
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
