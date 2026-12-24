//! Runs the model on the graphics card. Weights, history and results stay there.
//!
//! The steps are those of `model.rs`, in the same order. If every expert fits, a token is one
//! submission: the host writes the token's embedding, and the scores of the next token come back.
//! If not, each layer has slots for some of its experts. Then the host reads the router's scores,
//! brings the missing experts and lets the layer continue.
//!
//! ```text
//! graph.rs         one step of the model, and the device buffers it needs
//! graph/layers.rs  the shader steps of each layer
//! graph/slots.rs   experts that come and go, if they do not all fit
//! graph/load.rs    reads the weights from the file while the shaders compile
//! ```

mod layers;
mod load;
mod slots;

use std::cell::{Cell, RefCell};
use std::sync::Arc;
use std::time::Instant;

use artifacts::{Blob, ModelFile, Tensor};
use contracts::{Context, EngineError, ErrorCode, Result};
use families::{FeedForward, Mixer, ModelSpec};
use kernels::gpu::resident::{Buffer, Compute, Step, Uploader, Work};
use planner::{DevicePlan, DeviceReading, Limits, Memory, Plan, Workload};

use crate::expert_cache::ExpertStats;
use crate::model::{check_numbers, check_tokens};
use crate::sequence::Sequence;
use layers::Layer;
use load::Placement;

/// Memory of the driver and the compiled shaders, on the device and on the host.
const OVERHEAD: u64 = 256 << 20;

pub struct Graph {
    gpu: Compute,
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
    stats: RefCell<ExpertStats>,
}

/// Numbers in the device buffers that all layers share.
struct Sizes {
    /// The longest text, in tokens.
    context: usize,
    x: usize,
    /// Three parts of a short convolution, or the queries.
    mixed: usize,
    /// Result of the short convolution or of the attention.
    joined: usize,
    queries: usize,
    shared: usize,
    hidden: usize,
    routes: usize,
    jobs: usize,
    /// Results of single experts, only for layers with slots.
    parts: usize,
}

impl Sizes {
    fn new(spec: &ModelSpec, tokens: usize, context: usize) -> Self {
        let mut sizes = Self {
            context,
            x: spec.width,
            mixed: 0,
            joined: spec.width,
            queries: 0,
            shared: 0,
            hidden: 0,
            routes: 0,
            jobs: 4,
            parts: 0,
        };
        let rows = |tensor: &Tensor| tensor.dims[1] as usize;
        for layer in &spec.layers {
            match &layer.mixer {
                Mixer::Attention(a) => {
                    sizes.queries = sizes.queries.max(rows(&a.query));
                    sizes.shared = sizes.shared.max(rows(&a.key));
                }
                Mixer::ShortConv(c) => sizes.mixed = sizes.mixed.max(rows(&c.input)),
            }
            match &layer.feed_forward {
                FeedForward::Dense(d) => sizes.hidden = sizes.hidden.max(rows(&d.gate)),
                FeedForward::Routed(r) => {
                    sizes.hidden = sizes.hidden.max(rows(&r.experts[0].gate) * r.used);
                    sizes.routes = sizes.routes.max(r.experts.len());
                    sizes.jobs = sizes.jobs.max(4 * r.used);
                    sizes.parts = sizes.parts.max(r.used * spec.width);
                }
            }
        }
        sizes.mixed = sizes.mixed.max(sizes.queries);
        sizes.joined = sizes.joined.max(sizes.queries);
        for size in [
            &mut sizes.x,
            &mut sizes.mixed,
            &mut sizes.joined,
            &mut sizes.queries,
            &mut sizes.shared,
            &mut sizes.hidden,
            &mut sizes.routes,
            &mut sizes.jobs,
            &mut sizes.parts,
        ] {
            *size = (*size).max(1) * tokens;
        }
        sizes
    }

    fn total(&self) -> usize {
        // `x` has a normalized copy, keys and values are both `shared`, and dense layers have
        // their own jobs.
        2 * self.x
            + self.mixed
            + self.joined
            + self.queries
            + 2 * self.shared
            + self.hidden
            + self.routes
            + 2 * self.jobs
            + self.parts
    }
}

/// Numbers of the history: keys, values, both states of the short convolutions and the turns.
fn history(spec: &ModelSpec, context: usize) -> usize {
    let of_layer = |layer: &families::LayerSpec| match &layer.mixer {
        Mixer::Attention(a) => 2 * context * a.key_value_heads * a.head_width,
        Mixer::ShortConv(c) => 2 * (c.length - 1) * spec.width,
    };
    let turns = spec.layers.iter().map(|layer| match &layer.mixer {
        Mixer::Attention(a) => context * a.head_width,
        Mixer::ShortConv(_) => 0,
    });
    spec.layers.iter().map(of_layer).sum::<usize>() + turns.max().unwrap_or(0)
}

impl Graph {
    /// Puts the model on the graphics card. `weights` limits the bytes of its weights there. What
    /// is left after everything else becomes slots for experts.
    ///
    /// Nothing is read before the plan fits. An error leaves no device memory behind.
    pub fn load(
        file: &ModelFile,
        workload: Workload,
        weights: u64,
        limits: Limits,
    ) -> Result<Self> {
        let spec = families::read_model(file)?;
        if workload.context == 0
            || workload.context > spec.context as u64
            || !(1..=256).contains(&workload.tokens_per_step)
        {
            return Err(EngineError::invalid_request("invalid context or step size"));
        }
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

        let readers = (0..load::READERS)
            .map(|_| file.blob.reopen())
            .collect::<Result<Vec<_>>>()?;
        let placement = Placement::new(&spec, weights)?;
        let gpu = Compute::open()?;
        let context = workload.context as usize;
        let sizes = Sizes::new(&spec, workload.tokens_per_step as usize, context);
        let numbers = history(&spec, context) + sizes.total() + spec.vocabulary;
        let reading = || {
            gpu.memory()
                .map(|(total, free)| DeviceReading { total, free })
        };
        let device_plan =
            DevicePlan::with_allowance(placement.bytes, numbers as u64 * 4 + OVERHEAD, reading())?;

        let now = gpu.uniform()?;
        let x = gpu.numbers(sizes.x)?;
        let scores = gpu.numbers(spec.vocabulary)?;
        let build = |tables: &load::Tables| {
            layers::build(
                &gpu,
                &file.blob,
                &spec,
                tables,
                &placement,
                &sizes,
                [&now, &x, &scores],
            )
        };
        let (layers, end) = load::load(&gpu, &readers, &spec, &placement, build)?;

        let free = reading().map(|reading| reading.free);
        let stats = ExpertStats {
            device_plan,
            device_budget: weights,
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
            stats: RefCell::new(stats),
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
        (stats.gpu.submit, stats.gpu.wait) = (times.submit, times.wait);
        stats.gpu.shaders = times.shaders;
        stats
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
            if let Some(state) = &layer.state {
                self.gpu
                    .write(state, &vec![0f32; state.size() as usize / 4]);
            }
        }
        if let Some((_, free)) = self.gpu.memory() {
            let mut stats = self.stats.borrow_mut();
            stats.device_free = Some(free);
            stats.device_free_low = stats.device_free_low.map(|low| low.min(free));
        }
        Ok(Sequence::new(Arc::clone(&self.owner), capacity, Vec::new()))
    }

    /// Feeds `tokens` to the model and returns one score per possible next token.
    ///
    /// If this fails, the sequence is unchanged and can be used again.
    pub fn advance(&self, sequence: &mut Sequence, tokens: &[u32]) -> Result<Vec<f32>> {
        if !Arc::ptr_eq(&sequence.owner, &self.owner) {
            return Err(EngineError::invalid_request(
                "sequence belongs to a different model instance",
            ));
        }
        check_tokens(tokens, self.embedding.dims[1] as usize)?;
        sequence.check_room(tokens.len())?;
        if tokens.len() as u64 > self.plan.workload.tokens_per_step {
            return Err(EngineError::invalid_request(
                "step exceeds the planned token limit",
            ));
        }
        let scores = self.run(sequence.length(), tokens)?;
        // Until here the step only wrote behind the history and to the unused states.
        sequence.commit(tokens.len());
        self.turn.set(1 - self.turn.get());
        Ok(scores)
    }

    fn run(&self, position: usize, tokens: &[u32]) -> Result<Vec<f32>> {
        let started = Instant::now();
        self.gpu.write(&self.x, &self.embed(tokens)?);
        let count = tokens.len() as u32;
        self.gpu.write(&self.now, &[count, position as u32, 0, 0]);

        let mut stats = self.stats.borrow_mut();
        stats.embed_time += started.elapsed();
        let mut uploader = self.uploader.borrow_mut();
        let mut slots: Vec<_> = self.layers.iter().map(Layer::slots).collect();
        let mut work: Vec<Work> = Vec::new();
        for (index, (layer, slots)) in self.layers.iter().zip(&mut slots).enumerate() {
            let steps = layer.mixer[self.turn.get()].iter();
            let steps = steps.chain(&layer.feed_forward);
            work.extend(steps.map(|(step, each)| (step, each * count)));
            if let Some(slots) = slots {
                let mut scores = vec![0.0; tokens.len() * slots.experts.len()];
                self.gpu.read(&work, &slots.steps.routes, &mut scores)?;
                check_numbers(&scores, "router").at(format_args!("layer {index}"))?;
                work = slots
                    .run(&self.gpu, &self.readers, &mut uploader, &scores, &mut stats)
                    .at(format_args!("layer {index}"))?;
            } else {
                let used = u64::from(count) * layer.experts_per_token;
                stats.hits += used;
                stats.device_hits += used;
                stats.gpu_expert_rows += used;
            }
            // Windows stops a submission that runs for seconds, so a prompt goes by layers.
            if count > 1 {
                self.gpu.submit(&work);
                stats.device_submissions += 1;
                work.clear();
            }
        }
        work.extend(self.end.iter().map(|step| (step, 1)));
        let mut scores = vec![0.0; self.scores.size() as usize / 4];
        self.gpu.read(&work, &self.scores, &mut scores)?;
        check_numbers(&scores, "scores")?;
        stats.device_submissions += 1;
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

fn host_plan(spec: &ModelSpec, workload: Workload) -> Plan {
    let tokens = workload.tokens_per_step * spec.width as u64;
    Plan {
        workload,
        weights: 0,
        history: 0,
        working: (tokens + 2 * spec.vocabulary as u64) * 4 + load::HOST_BYTES,
        margin: OVERHEAD,
        experts: 0,
        expert_working_set: 0,
    }
}
