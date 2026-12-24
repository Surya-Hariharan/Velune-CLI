//! What a model is made of. Every size here was checked against the tensors in the file.

use artifacts::Tensor;

#[derive(Debug)]
pub struct ModelSpec {
    /// Numbers that describe one token between layers.
    pub width: usize,
    /// How many different tokens there are.
    pub vocabulary: usize,
    /// The most tokens the model was made for.
    pub context: usize,
    pub norm_epsilon: f32,
    /// One row per token.
    pub embedding: Tensor,
    pub output_norm: Tensor,
    /// Turns the last layer's result into one score per token. `None` means the embedding is used.
    pub output: Option<Tensor>,
    pub layers: Vec<LayerSpec>,
}

/// One layer: `x += mixer(norm(x))`, then `x += feed_forward(norm(x))`.
#[derive(Debug)]
pub struct LayerSpec {
    pub mixer_norm: Tensor,
    pub mixer: Mixer,
    pub feed_forward_norm: Tensor,
    pub feed_forward: FeedForward,
}

/// The part of a layer that looks at earlier tokens.
#[allow(clippy::large_enum_variant)] // There are only a few dozen layers.
#[derive(Debug)]
pub enum Mixer {
    Attention(AttentionSpec),
    ShortConv(ShortConvSpec),
}

#[derive(Debug)]
pub struct AttentionSpec {
    pub heads: usize,
    /// Several query heads share one key and value head.
    pub key_value_heads: usize,
    /// Numbers per head.
    pub head_width: usize,
    pub rotation_base: f32,
    pub query: Tensor,
    pub key: Tensor,
    pub value: Tensor,
    pub output: Tensor,
    /// LFM2 normalizes each head then uses split-half RoPE.
    /// Llama MoE uses unnormalized, adjacent rotary pairs.
    pub head_norms: Option<(Tensor, Tensor)>,
}

/// A weighted sum of the last few tokens, separately for each number of the width.
#[derive(Debug)]
pub struct ShortConvSpec {
    /// Tokens in the sum, including the current one.
    pub length: usize,
    /// Makes three results per token: `gate`, `scale` and `value`.
    pub input: Tensor,
    /// `length` weights for each number of the width, oldest token first.
    pub kernel: Tensor,
    pub output: Tensor,
}

/// The part of a layer that looks at one token at a time.
#[derive(Debug)]
pub enum FeedForward {
    Dense(DenseSpec),
    Routed(RoutedSpec),
}

/// `down(silu(gate(x)) * up(x))`
#[derive(Debug, Clone)]
pub struct DenseSpec {
    pub gate: Tensor,
    pub up: Tensor,
    pub down: Tensor,
}

/// An expert has the same form as an ordinary feed-forward network.
pub type ExpertSpec = DenseSpec;

/// A mixture of experts. A small router chooses a few experts for each token.
#[derive(Debug)]
pub struct RoutedSpec {
    /// Gives each expert a score.
    pub router: Tensor,
    /// Added to the scores to choose experts, but not to weigh their results.
    /// With no correction bias, use softmax over the selected raw logits.
    pub selection_bias: Option<Tensor>,
    /// Experts used for each token.
    pub used: usize,
    /// Multiplies the sum of the experts' results.
    pub scale: f32,
    pub experts: Vec<ExpertSpec>,
}
