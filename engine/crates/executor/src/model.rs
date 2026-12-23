//! The whole model: from tokens to the scores of the next token.

use std::sync::Mutex;

use artifacts::ModelFile;
use contracts::{Context, EngineError, ErrorCode, Result};
use families::{LayerSpec, ModelSpec};
use kernels::{Matrix, all_finite, rms_norm};

use crate::attention::Attention;
use crate::expert_cache::{ExpertCache, ExpertStats};
use crate::feed_forward::Dense;
use crate::observer::Observer;
use crate::routed::Routed;
use crate::sequence::{LayerState, Sequence};
use crate::short_conv::ShortConv;
use crate::weights::{load_matrix, load_values};

pub struct Model {
    file: ModelFile,
    width: usize,
    context: usize,
    norm_epsilon: f32,
    embedding: Matrix,
    output_norm: Vec<f32>,
    output: Option<Matrix>,
    layers: Vec<Layer>,
    experts: Mutex<ExpertCache>,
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
    /// most `expert_memory` bytes of them stay in memory.
    pub fn load(file: ModelFile, spec: ModelSpec, expert_memory: u64) -> Result<Self> {
        let blob = &file.blob;
        let layers = spec
            .layers
            .into_iter()
            .map(|layer| Layer::load(&file, layer))
            .collect::<Result<Vec<_>>>()?;
        let largest_expert = layers.iter().map(Layer::largest_expert).max().unwrap_or(0);
        Ok(Self {
            experts: Mutex::new(ExpertCache::new(expert_memory, largest_expert)?),
            width: spec.width,
            context: spec.context,
            norm_epsilon: spec.norm_epsilon,
            embedding: load_matrix(blob, &spec.embedding)?,
            output_norm: load_values(blob, &spec.output_norm)?,
            output: match &spec.output {
                Some(tensor) => Some(load_matrix(blob, tensor)?),
                None => None,
            },
            layers,
            file,
        })
    }

    pub fn expert_stats(&self) -> ExpertStats {
        let experts = self.experts.lock();
        experts.expect("no thread panicked with the cache").stats()
    }

    /// Starts an empty text of at most `capacity` tokens.
    pub fn new_sequence(&self, capacity: usize) -> Result<Sequence> {
        if capacity == 0 || capacity > self.context {
            return Err(EngineError::invalid_request(format!(
                "a text of {capacity} tokens, this model allows 1 to {}",
                self.context
            )));
        }
        let new_state = |layer: &Layer| match &layer.mixer {
            Mixer::Attention(attention) => attention.new_state(capacity),
            Mixer::ShortConv(conv) => Ok(conv.new_state()),
        };
        let layers = self.layers.iter().map(new_state).collect::<Result<_>>()?;
        Ok(Sequence::new(capacity, layers))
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
        self.check_tokens(tokens)?;
        sequence.check_room(tokens.len())?;
        let checkpoint = sequence.checkpoint();
        let result = self.run(sequence, tokens, observer);
        match &result {
            Ok(_) => sequence.commit(tokens.len()),
            Err(_) => sequence.restore(checkpoint),
        }
        result
    }

    fn check_tokens(&self, tokens: &[u32]) -> Result<()> {
        if tokens.is_empty() {
            return Err(EngineError::invalid_request("there are no tokens to read"));
        }
        let vocabulary = self.embedding.rows();
        match tokens.iter().find(|&&token| token as usize >= vocabulary) {
            None => Ok(()),
            Some(token) => Err(EngineError::invalid_request(format!(
                "token {token} does not exist, the model has {vocabulary}"
            ))),
        }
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
            let state = &mut sequence.layers[index];
            self.run_layer(layer, index, &mut x, position, state, observer)
                .at(format_args!("layer {index}"))?;
        }
        self.score_last_token(&x)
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

fn check_numbers(values: &[f32], stage: &str) -> Result<()> {
    if all_finite(values) {
        return Ok(());
    }
    Err(EngineError::new(
        ErrorCode::ExecutionFailed,
        format!("{stage}: a result is not a number"),
    ))
}
