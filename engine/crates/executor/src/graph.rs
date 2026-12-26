//! Runs the model on the graphics card. Weights, history and results stay there.
//!
//! The steps are those of `model.rs`, in the same order. If every expert fits, a token is one
//! submission: the host writes the token's embedding, and the scores of the next token come back.
//! If not, each layer has slots for some of its experts and the store keeps others in the computer's
//! memory. Then the host reads the router's scores. For a prompt it brings the missing experts to the
//! card. For one token the processor runs them.
//!
//! ```text
//! graph.rs         one step of the model, and the device buffers it needs
//! graph/layers.rs  the shader steps of each layer
//! graph/slots.rs   the experts of one layer, if they do not all fit
//! graph/store.rs   experts in the computer's memory
//! graph/load.rs    reads the weights from the file while the shaders compile
//! ```

mod layers;
mod load;
mod slots;
mod store;
mod thermal;

use std::cell::{Cell, RefCell};
use std::sync::Arc;
use std::time::{Duration, Instant};

use artifacts::{Blob, ModelFile, Tensor};
use contracts::{Context, EngineError, ErrorCode, Result};
use families::{ExpertSpec, FeedForward, Mixer, ModelSpec};
use kernels::gpu::resident::{Awake, Buffer, Compute, Step, Uploader, Work};
use planner::{DevicePlan, DeviceReading, Limits, Memory, Plan, Workload};

use crate::expert_cache::{ExpertStats, expert_bytes};
use crate::model::{check_numbers, check_tokens};
use crate::sequence::Sequence;
use layers::Layer;
use load::Placement;
pub(crate) use load::Reads;
use slots::Shared;
use store::Store;

/// Host memory of the driver and the compiled shaders.
const HOST_OVERHEAD: u64 = 256 << 20;
/// The same on the device, with what its allocator adds by rounding up. Local runs of an 8B model
/// needed up to 280 MiB, including the buffers counted separately.
const DEVICE_OVERHEAD: u64 = 320 << 20;
/// Leave room for delayed driver allocations and changes between device samples.
const DEVICE_CUSHION: u64 = 128 << 20;
const SAMPLE_INTERVAL: Duration = Duration::from_millis(100);

pub struct Graph {
    gpu: Compute,
    sampled: Cell<Instant>,
    guard: Option<thermal::Guard>,
    awake: Awake,
    /// The file, opened once for each thread that reads.
    readers: Vec<Blob>,
    embedding: Tensor,
    width: usize,
    plan: Plan,
    owner: Arc<()>,
    now: Buffer,
    x: Buffer,
    scores: Buffer,
    layers: Vec<Layer>,
    /// The last norm and the scores of the newest token.
    end: [Step; 2],
    /// Which of its two states each short convolution reads next.
    turn: Cell<usize>,
    uploader: RefCell<Uploader>,
    store: RefCell<Store>,
    stats: RefCell<ExpertStats>,
}

/// The most tokens in one step if every expert fits. Longer steps are hardly faster.
const STEP: u64 = 512;
/// The same if experts are missing. A step reads each of them at most once, so longer steps read
/// less from the drive.
const LONG_STEP: u64 = 2048;
/// Jobs of single experts in one submission. Enough to keep the device busy, and `hidden` stays
/// small.
const JOBS: usize = 1024;

/// Numbers in the device buffers that all layers share.
struct Sizes {
    /// The longest text, in tokens.
    context: usize,
    /// The longest step, up to a multiple of the eight tokens that share a matrix.
    tokens: usize,
    x: usize,
    /// Three parts of a short convolution, or what the attention needs in between. Later the results
    /// of single experts.
    parts: usize,
    /// Result of the short convolution or of the attention. Later that of `gate` and `up`.
    hidden: usize,
    queries: usize,
    shared: usize,
    routes: usize,
    /// Four words for each job.
    jobs: usize,
}

impl Sizes {
    fn new(spec: &ModelSpec, tokens: usize, context: usize) -> Self {
        let tokens = tokens.next_multiple_of(8);
        let mut sizes = Self {
            context,
            tokens,
            x: spec.width * tokens,
            parts: 1,
            hidden: spec.width * tokens,
            queries: 1,
            shared: 1,
            routes: 1,
            jobs: 1,
        };
        let grow = |size: &mut usize, to: usize| *size = to.max(*size);
        let rows = |tensor: &Tensor| tensor.dims[1] as usize;
        for layer in &spec.layers {
            match &layer.mixer {
                Mixer::Attention(a) => {
                    let shape = [a.heads, a.key_value_heads, a.head_width];
                    grow(&mut sizes.parts, rows(&a.query) * tokens);
                    grow(&mut sizes.parts, Compute::attend_sums(shape));
                    grow(&mut sizes.hidden, rows(&a.query) * tokens);
                    grow(&mut sizes.queries, rows(&a.query) * tokens);
                    grow(&mut sizes.shared, rows(&a.key) * tokens);
                }
                Mixer::ShortConv(c) => grow(&mut sizes.parts, rows(&c.input) * tokens),
            }
            match &layer.feed_forward {
                FeedForward::Dense(d) => grow(&mut sizes.hidden, rows(&d.gate) * tokens),
                FeedForward::Routed(r) => {
                    let jobs = JOBS.min(r.used * tokens);
                    grow(&mut sizes.parts, r.used * spec.width * tokens);
                    grow(&mut sizes.hidden, rows(&r.experts[0].gate) * jobs);
                    grow(&mut sizes.routes, r.experts.len() * tokens);
                    grow(&mut sizes.jobs, 4 * jobs);
                }
            }
        }
        sizes
    }

    fn total(&self) -> usize {
        // `x` has a normalized copy, and keys and values are both `shared`.
        2 * self.x
            + self.parts
            + self.hidden
            + self.queries
            + 2 * self.shared
            + self.routes
            + self.jobs
            + 4 * self.tokens
    }
}

/// Device words of the history: keys, values, four states of each short convolution and the turns.
fn history(spec: &ModelSpec, context: usize) -> usize {
    let of_layer = |layer: &families::LayerSpec| match &layer.mixer {
        Mixer::Attention(a) => 2 * context * Compute::stored([a.key_value_heads, a.head_width]),
        Mixer::ShortConv(c) => 4 * (c.length - 1) * spec.width,
    };
    let turns = spec.layers.iter().map(|layer| match &layer.mixer {
        Mixer::Attention(a) => context * a.head_width,
        Mixer::ShortConv(_) => 0,
    });
    spec.layers.iter().map(of_layer).sum::<usize>() + turns.max().unwrap_or(0)
}

impl Graph {
    /// Puts the model on the graphics card, with as many experts as its free memory has room for.
    /// `most` lowers the bytes of weights there, but cannot replace free memory readings.
    /// `workload` has the longest prompt as its step, and the graph may choose a shorter one.
    ///
    /// Nothing is read before the plan fits. An error leaves no device memory behind.
    pub fn load(
        file: &ModelFile,
        workload: Workload,
        most: Option<u64>,
        limits: Limits,
    ) -> Result<Self> {
        Self::load_with_guard(file, workload, most, limits, false)
    }

    /// Guarded execution requires GPU temperature telemetry throughout inference.
    pub fn load_with_guard(
        file: &ModelFile,
        workload: Workload,
        most: Option<u64>,
        limits: Limits,
        guarded: bool,
    ) -> Result<Self> {
        Self::open(
            file,
            workload,
            most,
            limits,
            guarded.then(thermal::Guard::default),
            false,
        )
    }

    /// Guard GPU temperature and system load throughout laptop operation.
    pub fn load_laptop(
        file: &ModelFile,
        workload: Workload,
        most: Option<u64>,
        limits: Limits,
    ) -> Result<Self> {
        Self::open(
            file,
            workload,
            most,
            limits,
            Some(thermal::Guard::laptop()?),
            false,
        )
    }

    /// Only a pre-allocation placement failure is eligible for CPU streaming.
    pub fn load_portable(
        file: &ModelFile,
        workload: Workload,
        most: Option<u64>,
        limits: Limits,
    ) -> Result<Self> {
        Self::open(
            file,
            workload,
            most,
            limits,
            Some(thermal::Guard::laptop()?),
            true,
        )
    }

    fn open(
        file: &ModelFile,
        mut workload: Workload,
        most: Option<u64>,
        limits: Limits,
        guard: Option<thermal::Guard>,
        portable: bool,
    ) -> Result<Self> {
        let laptop = guard.as_ref().filter(|g| g.is_laptop());
        let spec = families::read_model(file)?;
        if workload.context == 0
            || workload.context > spec.context as u64
            || workload.tokens_per_step == 0
        {
            return Err(EngineError::invalid_request("invalid context or step size"));
        }
        let longest = workload.tokens_per_step;
        workload.tokens_per_step = longest.min(if laptop.is_some() { 512 } else { LONG_STEP });
        let plan = host_plan(&spec, workload);
        let available = Memory::measure()?.available(&limits)?;
        if plan.total() > available {
            return Err(EngineError::new(
                ErrorCode::DoesNotFit,
                format!(
                    "the graph needs {} MiB of memory, {} MiB may be used",
                    plan.total().div_ceil(1 << 20),
                    available >> 20
                ),
            ));
        }

        let count = if laptop.is_some() {
            workload.threads.clamp(1, 4) as usize
        } else {
            load::READERS
        };
        let readers = (0..count)
            .map(|_| file.blob.reopen())
            .collect::<Result<Vec<_>>>()?;
        let gpu = Compute::open()?;
        if let Some(guard) = &guard {
            guard.check(&gpu, None)?;
        }
        let context = workload.context as usize;
        // The allocator rounds small buffers up to a power of two. The keys and values of a layer
        // can be that small, and would then take almost twice what is counted.
        let history = history(&spec, context.next_power_of_two());
        let initial = Some(device_reading(&gpu)?);
        let divide = |step: u64| -> Result<_> {
            let sizes = Sizes::new(&spec, step as usize, context);
            let numbers = history + sizes.total() + spec.vocabulary;
            let allowance = numbers as u64 * 4 + DEVICE_OVERHEAD + DEVICE_CUSHION;
            let limit = DevicePlan::weight_limit(most, allowance, initial)?;
            let placement = Placement::new(&spec, limit)?;
            Ok((step, sizes, allowance, limit, placement))
        };
        // Bound the amount of prompt work queued between host checks.
        let mut trial = longest.min(if laptop.is_some() { 128 } else { STEP });
        let mut divided = loop {
            match divide(trial) {
                Ok(placement) => break placement,
                Err(e) if portable && e.code == ErrorCode::DoesNotFit => {
                    if trial == 1 {
                        return Err(EngineError::unsupported(e.message));
                    }
                    trial = trial.div_ceil(2);
                }
                Err(e) => return Err(e),
            }
        };
        if !divided.4.complete
            && let Ok(long) = divide(longest.min(if laptop.is_some() { 512 } else { LONG_STEP }))
        {
            divided = long;
        }
        let (step, sizes, allowance, limit, placement) = divided;
        workload.tokens_per_step = step;
        let mut plan = host_plan(&spec, workload);
        // The rest of the memory is for the experts without a slot on the device.
        let experts = || spec.layers.iter().map(|layer| experts(&layer.feed_forward));
        let left_out = experts().zip(&placement.slots);
        let left_out = left_out.flat_map(|(experts, &slots)| &experts[slots..]);
        let left_out: u64 = left_out.map(expert_bytes).sum();
        let least = plan.experts;
        let room = available - (plan.total() - least);
        plan.experts = if placement.complete {
            0
        } else {
            left_out.max(least).min(room)
        };
        let counts = experts().map(<[_]>::len).collect::<Vec<_>>();
        let store = Store::new(&counts, [plan.experts, least, plan.working], limits);

        let now = gpu.uniform()?;
        let x = gpu.numbers(sizes.x)?;
        let scores = gpu.numbers(spec.vocabulary)?;
        let build = |tables: &load::Tables| {
            layers::build(
                (&gpu, laptop),
                &file.blob,
                &spec,
                tables,
                &placement,
                &sizes,
                [&now, &x, &scores],
            )
        };
        let (layers, end) = load::load(&gpu, &readers, &spec, &placement, laptop, build)?;

        if let Some(guard) = &guard {
            guard.check(&gpu, None)?;
        }
        let awake = gpu.awake()?;
        let free = Some(device_reading(&gpu)?.free);
        Memory::measure()?.check_floor()?;
        let stats = ExpertStats {
            device_source: gpu.memory_source(),
            device_plan: DevicePlan {
                weights: placement.bytes,
                allowance,
                initial,
            },
            device_budget: limit,
            device_bytes: placement.bytes,
            device_slots: placement.slots.iter().sum(),
            device_free: free,
            device_free_low: free,
            ..Default::default()
        };
        Ok(Self {
            width: spec.width,
            embedding: spec.embedding,
            readers,
            plan,
            owner: Arc::new(()),
            now,
            x,
            scores,
            layers,
            end,
            turn: Cell::new(0),
            uploader: RefCell::new(gpu.uploader()),
            store: RefCell::new(store),
            stats: RefCell::new(stats),
            awake,
            guard,
            sampled: Cell::new(Instant::now()),
            gpu,
        })
    }

    pub fn plan(&self) -> Plan {
        self.plan
    }

    pub fn device(&self) -> String {
        format!("{} ({}, graph)", self.gpu.name, self.gpu.driver)
    }

    pub fn expert_stats(&self) -> ExpertStats {
        let mut stats = *self.stats.borrow();
        let times = self.gpu.times();
        if let Some(guard) = &self.guard {
            stats.peak_gpu_c = Some(guard.peak.get());
            stats.load_holds = guard.load_holds.get();
            stats.load_hold_time = guard.load_paused.get();
            stats.cooling_holds = guard.holds.get();
            stats.cooling_time = guard.paused.get();
            stats.pacing_time = guard.paced.get();
        }
        stats.device_submissions = times.submissions;
        stats.device_buffers = self.gpu.buffer_bytes();
        stats.gpu = kernels::GpuStats {
            weight_upload: stats.gpu.weight_upload,
            ..times
        };
        let store = self.store.borrow();
        (stats.resident_bytes, stats.limit_bytes) = (store.bytes(), store.limit());
        (stats.peak_bytes, stats.evictions) = (store.peak, store.evictions);
        stats
    }

    /// Gives memory back if other programs need it. Every step does this by itself.
    pub fn check_memory(&self) -> Result<()> {
        if let Some(guard) = self.guard.as_ref().filter(|g| g.is_laptop()) {
            guard.poll(&self.gpu)?;
        }
        self.sample_device(&mut self.stats.borrow_mut())?;
        self.store.borrow_mut().check_memory()
    }

    fn sample_device(&self, stats: &mut ExpertStats) -> Result<()> {
        let free = device_reading(&self.gpu)?.free;
        stats.device_free = Some(free);
        stats.device_free_low = Some(stats.device_free_low.map_or(free, |low| low.min(free)));
        self.sampled.set(Instant::now());
        Ok(())
    }

    /// Starts an empty text of at most `capacity` tokens. The history is on the device, so there
    /// is one text at a time.
    pub fn new_sequence(&self, capacity: usize) -> Result<Sequence> {
        if Arc::strong_count(&self.owner) != 1 {
            return Err(EngineError::invalid_request(
                "drop the active sequence before starting another",
            ));
        }
        if capacity == 0 || capacity as u64 > self.plan.workload.context {
            return Err(EngineError::invalid_request(format!(
                "a text of {capacity} tokens, the plan allows 1 to {}",
                self.plan.workload.context
            )));
        }
        self.turn.set(0);
        for layer in &self.layers {
            if let Some([state, ..]) = &layer.states {
                self.gpu
                    .write(state, &vec![0f32; state.size() as usize / 4]);
            }
        }
        self.check_memory()?;
        Ok(Sequence::new(Arc::clone(&self.owner), capacity, Vec::new()))
    }

    /// Marks the end of the text as the place to go back to. The history before it stays as it is,
    /// so only the states of the short convolutions are copied.
    pub fn mark(&self, sequence: &mut Sequence) -> Result<()> {
        self.check_owner(sequence)?;
        let states = self.layers.iter().filter_map(|layer| layer.states.as_ref());
        self.gpu
            .copy(states.map(|states| [&states[self.turn.get()], &states[2]]));
        sequence.mark();
        Ok(())
    }

    /// The fourth buffer preserves a common prefix independently of the turn mark.
    pub fn prefix(&self, sequence: &mut Sequence, restore: bool) -> Result<()> {
        self.check_owner(sequence)?;
        if restore {
            sequence.restore_prefix()?;
        } else {
            sequence.save_prefix();
        }
        let states = self.layers.iter().filter_map(|l| l.states.as_ref());
        self.gpu.copy(states.map(|s| {
            if restore {
                [&s[3], &s[self.turn.get()]]
            } else {
                [&s[self.turn.get()], &s[3]]
            }
        }));
        Ok(())
    }

    /// Forgets everything after the mark, which stays.
    pub fn rewind(&self, sequence: &mut Sequence) -> Result<()> {
        self.check_owner(sequence)?;
        sequence.rewind()?;
        let states = self.layers.iter().filter_map(|layer| layer.states.as_ref());
        self.gpu
            .copy(states.map(|states| [&states[2], &states[self.turn.get()]]));
        Ok(())
    }

    fn check_owner(&self, sequence: &Sequence) -> Result<()> {
        if !Arc::ptr_eq(&sequence.owner, &self.owner) {
            return Err(EngineError::invalid_request(
                "sequence belongs to a different model instance",
            ));
        }
        Ok(())
    }

    /// Feeds `tokens` to the model and returns one score per possible next token.
    ///
    /// If this fails, the sequence is unchanged and can be used again.
    pub fn advance(&self, sequence: &mut Sequence, tokens: &[u32]) -> Result<Vec<f32>> {
        self.check_owner(sequence)?;
        check_tokens(tokens, self.embedding.dims[1] as usize)?;
        sequence.check_room(tokens.len())?;
        if tokens.len() as u64 > self.plan.workload.tokens_per_step {
            return Err(EngineError::invalid_request(
                "step exceeds the planned token limit",
            ));
        }
        let scores = self.run(sequence, tokens)?;
        // Until here the step only wrote behind the history and to the unused states.
        sequence.commit(tokens.len());
        self.turn.set(1 - self.turn.get());
        Ok(scores)
    }

    fn run(&self, sequence: &Sequence, tokens: &[u32]) -> Result<Vec<f32>> {
        let started = Instant::now();
        self.gpu.write(&self.x, &self.embed(tokens)?);
        let count = tokens.len() as u32;
        let several = usize::from(count > 1);
        let position = sequence.length() as u32;
        self.gpu.write(&self.now, &[count, position, 0, 0]);

        let mut stats = self.stats.borrow_mut();
        stats.embed_time += started.elapsed();
        let mut uploader = self.uploader.borrow_mut();
        let mut store = self.store.borrow_mut();
        let mut work: Vec<Work> = Vec::new();
        for (index, layer) in self.layers.iter().enumerate() {
            sequence.check_stop()?;
            if let Some(guard) = &self.guard {
                guard.pace(&self.gpu, stats.gpu.weight_upload, sequence)?;
            }
            if self.sampled.get().elapsed() >= SAMPLE_INTERVAL {
                self.sample_device(&mut stats)?;
            }
            store.check_memory()?;
            let steps = layer.mixer[self.turn.get()][several].iter();
            let steps = steps.chain(&layer.feed_forward[several]);
            work.extend(steps.map(|step| (step, count)));
            let Some((steps, slots)) = &layer.experts else {
                // Windows stops a submission that runs for seconds, so a prompt goes by layers.
                if count > 1 {
                    self.gpu.submit(&work);
                    work.clear();
                }
                continue;
            };
            if count == 1
                && let Some(chosen) = steps.on_device()
            {
                stats.hits += steps.used() as u64;
                stats.device_hits += steps.used() as u64;
                stats.gpu_expert_rows += steps.used() as u64;
                work.extend(chosen);
                continue;
            }
            let mut slots = slots.borrow_mut();
            let mut scores = vec![0.0; tokens.len() * slots.experts.len()];
            // The processor may need the input of the experts if there is one token.
            let mut x = vec![0.0; if count == 1 { self.width } else { 0 }];
            let results = &mut [
                (&steps.routes, &mut scores[..]),
                (&steps.normed, &mut x[..]),
            ];
            self.gpu.read_all(&work, results)?;
            uploader.released();
            check_numbers(&scores, "router").at(format_args!("layer {index}"))?;
            let mut shared = Shared {
                guard: self.guard.as_ref(),
                sequence,
                gpu: &self.gpu,
                awake: &self.awake,
                readers: &self.readers,
                uploader: &mut uploader,
                store: &mut store,
                stats: &mut stats,
            };
            work = slots
                .run(steps, &mut shared, &scores, &x)
                .at(format_args!("layer {index}"))?;
        }
        work.extend(self.end.iter().map(|step| (step, 1)));
        let mut scores = vec![0.0; self.scores.size() as usize / 4];
        self.gpu.read(&work, &self.scores, &mut scores)?;
        check_numbers(&scores, "scores")?;
        if let Some(guard) = &self.guard {
            guard.pace(&self.gpu, stats.gpu.weight_upload, sequence)?;
        }
        if self.sampled.get().elapsed() >= SAMPLE_INTERVAL {
            self.sample_device(&mut stats)?;
        }
        store.check_memory()?;
        Ok(scores)
    }

    /// The rows of the tokens, read from the file. The system keeps them in its file cache.
    fn embed(&self, tokens: &[u32]) -> Result<Vec<f32>> {
        let decode = kernels::decoder(self.embedding.encoding)?;
        let mut packed = vec![0; self.embedding.row_bytes as usize];
        let mut x = vec![0.0; tokens.len() * self.width];
        for (&token, row) in tokens.iter().zip(x.chunks_exact_mut(self.width)) {
            let offset = self.embedding.offset + u64::from(token) * self.embedding.row_bytes;
            self.readers[0]
                .read_exact_at(&mut packed, offset)
                .at("embedding")?;
            decode(&packed, row);
        }
        Ok(x)
    }
}

fn device_reading(gpu: &Compute) -> Result<DeviceReading> {
    let (total, free) = gpu.memory().ok_or_else(|| {
        EngineError::new(
            ErrorCode::DoesNotFit,
            "lost GPU memory readings, cannot verify the reserve",
        )
    })?;
    let reading = DeviceReading { total, free };
    reading.check_reserve()?;
    Ok(reading)
}

fn experts(feed_forward: &FeedForward) -> &[ExpertSpec] {
    match feed_forward {
        FeedForward::Dense(_) => &[],
        FeedForward::Routed(routed) => &routed.experts,
    }
}

/// With room for the fewest experts, those of one token in one layer.
fn host_plan(spec: &ModelSpec, workload: Workload) -> Plan {
    let tokens = workload.tokens_per_step * spec.width as u64;
    let experts = spec.layers.iter().map(|layer| match &layer.feed_forward {
        FeedForward::Dense(_) => 0,
        FeedForward::Routed(routed) => routed.used as u64 * expert_bytes(&routed.experts[0]),
    });
    Plan {
        workload,
        weights: 0,
        history: 0,
        working: (tokens + 2 * spec.vocabulary as u64) * 4 + load::host_bytes(spec),
        margin: HOST_OVERHEAD,
        experts: experts.max().unwrap_or(0),
        expert_working_set: 0,
    }
}
