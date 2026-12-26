//! The whole model: from tokens to the scores of the next token.

use planner::{Limits, Plan, plan};
use std::cell::RefCell;
use std::sync::Arc;

use artifacts::ModelFile;
use contracts::{Context, EngineError, ErrorCode, Result};
use families::LayerSpec;
use kernels::{Matrix, all_finite, rms_norm};

use crate::attention::Attention;
use crate::expert_cache::{ExpertCache, ExpertStats};
use crate::feed_forward::Dense;
use crate::host_guard::HostGuard;
use crate::observer::Observer;
use crate::routed::Routed;
use crate::sequence::{LayerState, Sequence};
use crate::short_conv::ShortConv;
use crate::weights::{load_matrix, load_values};

pub struct Model {
    guard: Option<RefCell<HostGuard>>,
    file: ModelFile,
    width: usize,
    plan: Plan,
    owner: Arc<()>,
    norm_epsilon: f32,
    embedding: Matrix,
    output_norm: Vec<f32>,
    output: Option<Matrix>,
    layers: Vec<Layer>,
    experts: RefCell<ExpertCache>,
}

struct Layer {
    mixer_norm: Vec<f32>,
    mixer: Mixer,
    feed_forward_norm: Vec<f32>,
    feed_forward: FeedForward,
}

#[allow(clippy::large_enum_variant)] // There are only a few dozen layers.
enum Mixer {
    Attention(Attention),
    ShortConv(ShortConv),
}

enum FeedForward {
    Dense(Dense),
    Routed(Routed),
}

impl Model {
    /// Reads every weight except the experts. Those are read when a token needs them, and at
    /// most the planned number of bytes stay in the cache.
    pub fn load(file: ModelFile, budget: Plan, limits: Limits) -> Result<Self> {
        Self::open(file, budget, limits, None)
    }

    /// Stream on the CPU with load and memory checks even during loading.
    pub fn load_guarded(file: ModelFile, budget: Plan, limits: Limits) -> Result<Self> {
        Self::open(file, budget, limits, Some(HostGuard::new()?))
    }

    fn open(
        file: ModelFile,
        budget: Plan,
        limits: Limits,
        mut guard: Option<HostGuard>,
    ) -> Result<Self> {
        let spec = families::read_model(&file)?;
        let available = planner::Memory::measure()?.available(&limits)?;
        let required = [
            budget.weights,
            budget.history,
            budget.working,
            budget.margin,
            budget.experts,
        ]
        .into_iter()
        .try_fold(0u64, u64::checked_add)
        .ok_or_else(|| EngineError::invalid_request("invalid plan size"))?;
        if plan(&spec, &budget.workload, required)? != budget {
            return Err(EngineError::invalid_request(
                "plan does not match the model",
            ));
        }
        let budget = plan(&spec, &budget.workload, required.min(available))?;
        let blob = &file.blob;
        let layers = spec
            .layers
            .into_iter()
            .map(|layer| {
                if let Some(g) = &mut guard {
                    g.cpu(None)?;
                }
                Layer::load(&file, layer)
            })
            .collect::<Result<Vec<_>>>()?;
        let largest_expert = layers.iter().map(Layer::largest_expert).max().unwrap_or(0);
        Ok(Self {
            experts: RefCell::new(ExpertCache::new(budget.experts, largest_expert, limits)?),
            width: spec.width,
            plan: budget,
            owner: Arc::new(()),
            norm_epsilon: spec.norm_epsilon,
            embedding: load_matrix(blob, &spec.embedding)?,
            output_norm: load_values(blob, &spec.output_norm)?,
            output: match &spec.output {
                Some(tensor) => Some(load_matrix(blob, tensor)?),
                None => None,
            },
            guard: guard.map(RefCell::new),
            layers,
            file,
        })
    }

    pub fn check_memory(&self) -> Result<()> {
        if let Some(g) = &self.guard {
            g.borrow_mut().cpu(None)?;
        }
        self.experts.borrow_mut().check_pressure()?;
        planner::Memory::measure()?.check_floor()
    }

    pub fn prefix(&self, sequence: &mut Sequence, restore: bool) -> Result<()> {
        if !Arc::ptr_eq(&sequence.owner, &self.owner) {
            return Err(EngineError::invalid_request(
                "sequence belongs to another model",
            ));
        }
        if restore {
            sequence.restore_prefix()
        } else {
            sequence.save_prefix();
            Ok(())
        }
    }

    pub fn plan(&self) -> Plan {
        self.plan
    }

    pub fn set_prefetch(&self, enabled: bool) {
        self.set_prefetch_depth(usize::from(enabled))
            .expect("zero or one reader");
    }

    /// Concurrent known misses, capped at four and charged to the host cache.
    pub fn set_prefetch_depth(&self, depth: usize) -> Result<()> {
        self.experts.borrow_mut().set_prefetch_depth(depth)
    }

    pub fn expert_stats(&self) -> ExpertStats {
        self.experts.borrow().stats()
    }

    /// Starts an empty text of at most `capacity` tokens.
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
        self.experts.borrow_mut().check_pressure()?;
        let new_state = |layer: &Layer| match &layer.mixer {
            Mixer::Attention(attention) => attention.new_state(capacity),
            Mixer::ShortConv(conv) => Ok(conv.new_state()),
        };
        let layers = self.layers.iter().map(new_state).collect::<Result<_>>()?;
        Ok(Sequence::new(Arc::clone(&self.owner), capacity, layers))
    }

    /// Marks the end of the text as the place to go back to, instead of an earlier one.
    pub fn mark(&self, sequence: &mut Sequence) {
        sequence.mark();
    }

    /// Forgets everything after the mark, which stays.
    pub fn rewind(&self, sequence: &mut Sequence) -> Result<()> {
        sequence.rewind()
    }

    /// Feeds `tokens` to the model and returns one score per possible next token.
    ///
    /// If this fails, the sequence is unchanged and can be used again.
    pub fn advance(
        &self,
        sequence: &mut Sequence,
        tokens: &[u32],
        observer: &mut dyn Observer,
    ) -> Result<Vec<f32>> {
        if !Arc::ptr_eq(&sequence.owner, &self.owner) {
            return Err(EngineError::invalid_request(
                "sequence belongs to a different model instance",
            ));
        }
        check_tokens(tokens, self.embedding.rows())?;
        sequence.check_room(tokens.len())?;
        if tokens.len() as u64 > self.plan.workload.tokens_per_step
            || rayon::current_num_threads() as u64 > self.plan.workload.threads
        {
            return Err(EngineError::invalid_request(
                "step exceeds the planned token or thread limit",
            ));
        }
        let checkpoint = sequence.checkpoint();
        let result = self.run(sequence, tokens, observer);
        match &result {
            Ok(_) => sequence.commit(tokens.len()),
            Err(_) => sequence.restore(&checkpoint),
        }
        result
    }

    fn run(
        &self,
        sequence: &mut Sequence,
        tokens: &[u32],
        observer: &mut dyn Observer,
    ) -> Result<Vec<f32>> {
        let position = sequence.length();
        let mut x: Vec<f32> = tokens
            .iter()
            .flat_map(|&token| self.embedding.row(token as usize))
            .collect();
        for (index, layer) in self.layers.iter().enumerate() {
            sequence.check_stop()?;
            if let Some(g) = &self.guard {
                g.borrow_mut().cpu(Some(sequence))?;
            }
            self.experts.borrow_mut().check_pressure()?;
            let state = &mut sequence.layers[index];
            self.run_layer(layer, index, &mut x, position, state, observer)
                .at(format_args!("layer {index}"))?;
        }
        let logits = self.score_last_token(&x)?;
        self.experts.borrow_mut().check_pressure()?;
        Ok(logits)
    }

    fn run_layer(
        &self,
        layer: &Layer,
        index: usize,
        x: &mut [f32],
        position: usize,
        state: &mut LayerState,
        observer: &mut dyn Observer,
    ) -> Result<()> {
        let normed = self.normalize(x, &layer.mixer_norm);
        let mixed = match (&layer.mixer, state) {
            (Mixer::Attention(attention), LayerState::Attention { keys, values }) => {
                attention.forward(&normed, position, self.norm_epsilon, keys, values)
            }
            (Mixer::ShortConv(conv), LayerState::ShortConv { recent }) => {
                conv.forward(&normed, recent)
            }
            _ => {
                return Err(EngineError::invalid_request(
                    "the sequence belongs to another model",
                ));
            }
        };
        finish_stage(x, &mixed, index, "mixer", observer)?;

        let normed = self.normalize(x, &layer.feed_forward_norm);
        let result = match &layer.feed_forward {
            FeedForward::Dense(dense) => dense.forward(&normed),
            FeedForward::Routed(routed) => {
                routed.forward(&normed, &self.file.blob, &self.experts, index, observer)?
            }
        };
        finish_stage(x, &result, index, "feed_forward", observer)
    }

    fn normalize(&self, x: &[f32], weight: &[f32]) -> Vec<f32> {
        let mut normed = x.to_vec();
        for token in normed.chunks_exact_mut(self.width) {
            rms_norm(token, weight, self.norm_epsilon);
        }
        normed
    }

    fn score_last_token(&self, x: &[f32]) -> Result<Vec<f32>> {
        let last = self.normalize(&x[x.len() - self.width..], &self.output_norm);
        let scores = self
            .output
            .as_ref()
            .unwrap_or(&self.embedding)
            .multiply(&last);
        check_numbers(&scores, "scores")?;
        Ok(scores)
    }
}

impl Layer {
    fn largest_expert(&self) -> u64 {
        match &self.feed_forward {
            FeedForward::Dense(_) => 0,
            FeedForward::Routed(routed) => routed.largest_expert(),
        }
    }

    fn load(file: &ModelFile, spec: LayerSpec) -> Result<Self> {
        let blob = &file.blob;
        Ok(Self {
            mixer_norm: load_values(blob, &spec.mixer_norm)?,
            mixer: match &spec.mixer {
                families::Mixer::Attention(spec) => Mixer::Attention(Attention::load(blob, spec)?),
                families::Mixer::ShortConv(spec) => Mixer::ShortConv(ShortConv::load(blob, spec)?),
            },
            feed_forward_norm: load_values(blob, &spec.feed_forward_norm)?,
            feed_forward: match spec.feed_forward {
                families::FeedForward::Dense(spec) => FeedForward::Dense(Dense::load(blob, &spec)?),
                families::FeedForward::Routed(spec) => {
                    FeedForward::Routed(Routed::load(blob, spec)?)
                }
            },
        })
    }
}

/// Checks a stage's result, shows it to the observer and adds it to the tokens.
fn finish_stage(
    x: &mut [f32],
    result: &[f32],
    layer: usize,
    name: &str,
    observer: &mut dyn Observer,
) -> Result<()> {
    check_numbers(result, name)?;
    observer.stage(layer, name, result)?;
    for (x, value) in x.iter_mut().zip(result) {
        *x += value;
    }
    Ok(())
}

pub(crate) fn check_tokens(tokens: &[u32], vocabulary: usize) -> Result<()> {
    if tokens.is_empty() {
        return Err(EngineError::invalid_request("there are no tokens to read"));
    }
    match tokens.iter().find(|&&token| token as usize >= vocabulary) {
        None => Ok(()),
        Some(token) => Err(EngineError::invalid_request(format!(
            "token {token} does not exist, the model has {vocabulary}"
        ))),
    }
}

pub(crate) fn check_numbers(values: &[f32], stage: &str) -> Result<()> {
    if all_finite(values) {
        return Ok(());
    }
    Err(EngineError::new(
        ErrorCode::ExecutionFailed,
        format!("{stage}: a result is not a number"),
    ))
}
