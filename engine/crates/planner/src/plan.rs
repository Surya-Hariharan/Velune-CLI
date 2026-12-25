//! Divides the memory. What the model must have comes first, the expert cache gets the rest.
//!
//! The sizes follow the code in the `executor` crate. When a buffer changes there, change it here.

use artifacts::Tensor;
use contracts::{EngineError, ErrorCode, Result};
use families::{AttentionSpec, DenseSpec, FeedForward, LayerSpec, Mixer, ModelSpec, ShortConvSpec};

use crate::mib;

/// Bytes of one unpacked number.
const NUMBER: u64 = size_of::<f32>() as u64;
/// Thread stacks and memory the allocator holds back.
const MARGIN: u64 = 64 << 20;

/// What the engine is asked to do.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Workload {
    /// The longest text, in tokens.
    pub context: u64,
    /// The most tokens read in one step.
    pub tokens_per_step: u64,
    pub threads: u64,
}

/// Bytes for each part of the engine.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Plan {
    pub workload: Workload,
    /// Every weight except the experts.
    pub weights: u64,
    /// What the model remembers about the text.
    pub history: u64,
    /// Results that exist only during one step.
    pub working: u64,
    pub margin: u64,
    /// The most the expert cache may hold.
    pub experts: u64,
    /// Upper bound on the distinct packed expert weights needed for one decode step.
    /// These bytes are a reuse target, not an additional allocation.
    pub expert_working_set: u64,
}

pub fn plan(spec: &ModelSpec, workload: &Workload, available: u64) -> Result<Plan> {
    if !(1..=256).contains(&workload.tokens_per_step) || !(1..=65536).contains(&workload.threads) {
        return Err(EngineError::invalid_request(
            "invalid step size or thread count",
        ));
    }
    // The second limit keeps the sizes below far away from the largest u64.
    let longest = (spec.context as u64).min(u64::from(u32::MAX));
    if workload.context == 0 || workload.context > longest {
        return Err(EngineError::invalid_request(format!(
            "a text of {} tokens, this model allows 1 to {longest}",
            workload.context
        )));
    }
    let mut plan = Plan {
        workload: *workload,
        weights: weights(spec),
        history: spec.layers.iter().map(|l| history(l, workload)).sum(),
        working: working(spec, workload),
        margin: MARGIN,
        experts: 0,
        expert_working_set: spec
            .layers
            .iter()
            .map(|layer| match &layer.feed_forward {
                FeedForward::Dense(_) => 0,
                FeedForward::Routed(r) => {
                    r.experts.iter().map(dense_weights).max().unwrap_or(0) * r.used as u64
                }
            })
            .sum(),
    };
    let (largest, all) = expert_sizes(spec);
    let required = plan.total() + largest;
    if required > available {
        return Err(EngineError::new(
            ErrorCode::DoesNotFit,
            format!(
                "this model needs at least {} MiB, but only {} MiB may be used \
                 (weights {}, history of {} tokens {}, working space {}, margin {}, one expert {})",
                mib(required) + 1,
                mib(available),
                mib(plan.weights),
                workload.context,
                mib(plan.history),
                mib(plan.working),
                mib(plan.margin),
                mib(largest),
            ),
        ));
    }
    plan.experts = all.min(available - plan.total());
    Ok(plan)
}

/// Prefer the largest useful prompt step. Reduce scratch space if one expert would not fit.
pub fn plan_prompt(
    spec: &ModelSpec,
    context: u64,
    prompt: u64,
    threads: u64,
    available: u64,
) -> Result<Plan> {
    if prompt == 0 || prompt > context {
        return Err(EngineError::invalid_request("invalid prompt length"));
    }
    let mut tokens_per_step = prompt.min(256);
    loop {
        let workload = Workload {
            context,
            tokens_per_step,
            threads,
        };
        match plan(spec, &workload, available) {
            Err(error) if error.code == ErrorCode::DoesNotFit && tokens_per_step > 1 => {
                tokens_per_step = tokens_per_step.div_ceil(2);
            }
            result => return result,
        }
    }
}

impl Plan {
    pub fn cache_shortfall(&self) -> u64 {
        self.expert_working_set.saturating_sub(self.experts)
    }

    pub fn total(&self) -> u64 {
        self.weights + self.history + self.working + self.margin + self.experts
    }
}

/// Size of the largest expert and of all experts together.
fn expert_sizes(spec: &ModelSpec) -> (u64, u64) {
    let sizes = spec
        .layers
        .iter()
        .flat_map(|layer| match &layer.feed_forward {
            FeedForward::Dense(_) => [].iter(),
            FeedForward::Routed(routed) => routed.experts.iter(),
        });
    sizes
        .map(dense_weights)
        .fold((0, 0), |(largest, all), size| {
            (largest.max(size), all + size)
        })
}

// --- weights ---

fn weights(spec: &ModelSpec) -> u64 {
    let output = spec.output.as_ref().map_or(0, |output| output.bytes);
    let layers: u64 = spec.layers.iter().map(layer_weights).sum();
    spec.embedding.bytes + unpacked(&spec.output_norm) + output + layers
}

fn layer_weights(layer: &LayerSpec) -> u64 {
    let mixer = match &layer.mixer {
        Mixer::Attention(a) => {
            let matrices = a.query.bytes + a.key.bytes + a.value.bytes + a.output.bytes;
            matrices
                + a.head_norms
                    .as_ref()
                    .map_or(0, |(q, k)| unpacked(q) + unpacked(k))
        }
        Mixer::ShortConv(c) => c.input.bytes + c.output.bytes + unpacked(&c.kernel),
    };
    let feed_forward = match &layer.feed_forward {
        FeedForward::Dense(dense) => dense_weights(dense),
        FeedForward::Routed(r) => r.router.bytes + r.selection_bias.as_ref().map_or(0, unpacked),
    };
    unpacked(&layer.mixer_norm) + mixer + unpacked(&layer.feed_forward_norm) + feed_forward
}

fn dense_weights(dense: &DenseSpec) -> u64 {
    dense.gate.bytes + dense.up.bytes + dense.down.bytes
}

/// Norms, biases and kernels are kept unpacked.
fn unpacked(tensor: &Tensor) -> u64 {
    tensor.dims.iter().product::<u64>() * NUMBER
}

// --- history ---

fn history(layer: &LayerSpec, workload: &Workload) -> u64 {
    match &layer.mixer {
        Mixer::Attention(a) => 2 * key_width(a) * workload.context * NUMBER,
        // The other copies are the checkpoint of a running step and the marked place in the text.
        Mixer::ShortConv(c) => 3 * recent_numbers(c) * NUMBER,
    }
}

/// Numbers in the keys of one token. The values are as large.
fn key_width(attention: &AttentionSpec) -> u64 {
    (attention.key_value_heads * attention.head_width) as u64
}

/// Inputs of earlier tokens that a short convolution needs.
fn recent_numbers(conv: &ShortConvSpec) -> u64 {
    (conv.length as u64 - 1) * rows(&conv.output)
}

// --- working space ---

/// An upper bound. It adds buffers of one layer that do not all exist at the same moment.
fn working(spec: &ModelSpec, workload: &Workload) -> u64 {
    let width = spec.width as u64;
    let of_layer = |layer| mixer_numbers(layer, width) + feed_forward_numbers(layer, width);
    let largest_layer = spec.layers.iter().map(of_layer).max().unwrap_or(0);
    // The tokens themselves, their normalized copy and the result of the running stage.
    let per_token = 3 * width + largest_layer;
    // One unpacked matrix row, and how much attention gives to each earlier token.
    let per_thread = widest_row(spec) + workload.context;
    let scores = 2 * spec.vocabulary as u64;
    let recent: u64 = spec
        .layers
        .iter()
        .map(|layer| match &layer.mixer {
            Mixer::Attention(_) => 0,
            Mixer::ShortConv(conv) => recent_numbers(conv),
        })
        .max()
        .unwrap_or(0);
    (per_token * workload.tokens_per_step + per_thread * workload.threads + scores + recent)
        * NUMBER
}

/// Numbers per token. A matrix needs its result twice, because it is reordered at the end.
fn mixer_numbers(layer: &LayerSpec, width: u64) -> u64 {
    match &layer.mixer {
        Mixer::Attention(a) => 3 * rows(&a.query) + 4 * key_width(a) + 2 * width,
        Mixer::ShortConv(c) => 2 * rows(&c.input) + 4 * width,
    }
}

fn feed_forward_numbers(layer: &LayerSpec, width: u64) -> u64 {
    match &layer.feed_forward {
        FeedForward::Dense(dense) => dense_numbers(dense, width),
        FeedForward::Routed(routed) => {
            let expert = routed.experts.iter().map(|e| dense_numbers(e, width)).max();
            // Scores, one result per chosen expert, the expert's input and the sum.
            let routes = 4 * rows(&routed.router) + (routed.used as u64 + 2) * width;
            routes + expert.unwrap_or(0)
        }
    }
}

fn dense_numbers(dense: &DenseSpec, width: u64) -> u64 {
    2 * (rows(&dense.gate) + rows(&dense.up) + width)
}

fn rows(matrix: &Tensor) -> u64 {
    matrix.dims[1]
}

fn widest_row(spec: &ModelSpec) -> u64 {
    let inner = spec.layers.iter().map(|layer| match &layer.feed_forward {
        FeedForward::Dense(dense) => rows(&dense.gate),
        FeedForward::Routed(routed) => routed
            .experts
            .iter()
            .map(|e| rows(&e.gate))
            .max()
            .unwrap_or(0),
    });
    let attention = spec.layers.iter().filter_map(|layer| match &layer.mixer {
        Mixer::Attention(a) => Some(rows(&a.query)),
        Mixer::ShortConv(_) => None,
    });
    inner
        .chain(attention)
        .max()
        .unwrap_or(0)
        .max(spec.width as u64)
}
