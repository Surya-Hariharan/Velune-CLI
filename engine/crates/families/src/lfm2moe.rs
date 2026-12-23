//! The LFM2 mixture-of-experts family, for example `lfm2.5:8b`.
//!
//! - A layer uses attention, or a short convolution when its key/value head count is 0.
//! - The first few layers have an ordinary feed-forward network. The others are routed.
//! - The router scores experts with a sigmoid. The chosen scores are divided by their sum.

use artifacts::{Metadata, ModelFile};
use contracts::{EngineError, Result};

use crate::binder::Binder;
use crate::spec::{
    AttentionSpec, DenseSpec, FeedForward, LayerSpec, Mixer, ModelSpec, RoutedSpec, ShortConvSpec,
};

pub const ARCHITECTURE: &str = "lfm2moe";

/// GGUF's number for a sigmoid router.
const SIGMOID_ROUTER: u64 = 2;

/// Every setting this file understands. Another one could change the result, so it is refused.
const KNOWN_SETTINGS: &[&str] = &[
    "attention.head_count",
    "attention.head_count_kv",
    "attention.key_length",
    "attention.layer_norm_rms_epsilon",
    "attention.value_length",
    "block_count",
    "context_length",
    "embedding_length",
    "expert_count",
    "expert_feed_forward_length",
    "expert_gating_func",
    "expert_used_count",
    "expert_weights_scale",
    "feed_forward_length",
    "leading_dense_block_count",
    "rope.freq_base",
    "shortconv.l_cache",
    "vocab_size",
];

struct Settings {
    width: usize,
    vocabulary: usize,
    context: usize,
    norm_epsilon: f32,
    dense_layers: usize,
    dense_width: usize,
    heads: usize,
    /// For each layer. 0 means a short convolution.
    key_value_heads: Vec<u64>,
    head_width: usize,
    rotation_base: f32,
    conv_length: usize,
    experts: usize,
    experts_used: usize,
    expert_width: usize,
    expert_scale: f32,
}

pub fn read(file: &ModelFile) -> Result<ModelSpec> {
    let settings = Settings::read(&file.metadata, file.tensors().len())?;
    let mut binder = Binder::new(file);
    let width = settings.width;

    let embedding = binder.tensor("token_embd.weight", &[width, settings.vocabulary])?;
    let output_norm = binder.tensor("token_embd_norm.weight", &[width])?;
    let output = binder.optional("output.weight", &[width, settings.vocabulary])?;
    let layers = (0..settings.key_value_heads.len())
        .map(|index| read_layer(&mut binder, &settings, index))
        .collect::<Result<_>>()?;
    binder.finish()?;

    Ok(ModelSpec {
        width,
        vocabulary: settings.vocabulary,
        context: settings.context,
        norm_epsilon: settings.norm_epsilon,
        embedding,
        output_norm,
        output,
        layers,
    })
}

fn read_layer(binder: &mut Binder, settings: &Settings, index: usize) -> Result<LayerSpec> {
    let name = |part: &str| format!("blk.{index}.{part}");
    let mixer_norm = binder.tensor(&name("attn_norm.weight"), &[settings.width])?;
    let mixer = match settings.key_value_heads[index] as usize {
        0 => Mixer::ShortConv(read_short_conv(binder, settings, &name)?),
        heads => Mixer::Attention(read_attention(binder, settings, heads, &name)?),
    };
    let feed_forward_norm = binder.tensor(&name("ffn_norm.weight"), &[settings.width])?;
    let feed_forward = if index < settings.dense_layers {
        FeedForward::Dense(read_dense(binder, settings, &name)?)
    } else {
        FeedForward::Routed(read_routed(binder, settings, &name)?)
    };
    Ok(LayerSpec {
        mixer_norm,
        mixer,
        feed_forward_norm,
        feed_forward,
    })
}

fn read_attention(
    binder: &mut Binder,
    settings: &Settings,
    key_value_heads: usize,
    name: &dyn Fn(&str) -> String,
) -> Result<AttentionSpec> {
    let width = settings.width;
    let query_width = settings.heads * settings.head_width;
    let key_width = key_value_heads * settings.head_width;
    Ok(AttentionSpec {
        heads: settings.heads,
        key_value_heads,
        head_width: settings.head_width,
        rotation_base: settings.rotation_base,
        query: binder.tensor(&name("attn_q.weight"), &[width, query_width])?,
        key: binder.tensor(&name("attn_k.weight"), &[width, key_width])?,
        value: binder.tensor(&name("attn_v.weight"), &[width, key_width])?,
        output: binder.tensor(&name("attn_output.weight"), &[query_width, width])?,
        head_norms: Some((
            binder.tensor(&name("attn_q_norm.weight"), &[settings.head_width])?,
            binder.tensor(&name("attn_k_norm.weight"), &[settings.head_width])?,
        )),
    })
}

fn read_short_conv(
    binder: &mut Binder,
    settings: &Settings,
    name: &dyn Fn(&str) -> String,
) -> Result<ShortConvSpec> {
    let width = settings.width;
    let length = settings.conv_length;
    Ok(ShortConvSpec {
        length,
        input: binder.tensor(&name("shortconv.in_proj.weight"), &[width, 3 * width])?,
        kernel: binder.tensor(&name("shortconv.conv.weight"), &[length, width])?,
        output: binder.tensor(&name("shortconv.out_proj.weight"), &[width, width])?,
    })
}

fn read_dense(
    binder: &mut Binder,
    settings: &Settings,
    name: &dyn Fn(&str) -> String,
) -> Result<DenseSpec> {
    let (width, inner) = (settings.width, settings.dense_width);
    Ok(DenseSpec {
        gate: binder.tensor(&name("ffn_gate.weight"), &[width, inner])?,
        up: binder.tensor(&name("ffn_up.weight"), &[width, inner])?,
        down: binder.tensor(&name("ffn_down.weight"), &[inner, width])?,
    })
}

fn read_routed(
    binder: &mut Binder,
    settings: &Settings,
    name: &dyn Fn(&str) -> String,
) -> Result<RoutedSpec> {
    let (width, inner, count) = (settings.width, settings.expert_width, settings.experts);
    // Each of these three tensors holds that part of every expert.
    let gate = binder.tensor(&name("ffn_gate_exps.weight"), &[width, inner, count])?;
    let up = binder.tensor(&name("ffn_up_exps.weight"), &[width, inner, count])?;
    let down = binder.tensor(&name("ffn_down_exps.weight"), &[inner, width, count])?;
    let experts = (0..count as u64)
        .map(|expert| {
            Ok(DenseSpec {
                gate: gate.slice(expert)?,
                up: up.slice(expert)?,
                down: down.slice(expert)?,
            })
        })
        .collect::<Result<_>>()?;
    Ok(RoutedSpec {
        router: binder.tensor(&name("ffn_gate_inp.weight"), &[width, count])?,
        selection_bias: Some(binder.tensor(&name("exp_probs_b.bias"), &[count])?),
        used: settings.experts_used,
        scale: settings.expert_scale,
        experts,
    })
}

impl Settings {
    fn read(metadata: &Metadata, tensor_count: usize) -> Result<Self> {
        refuse_unknown_settings(metadata)?;
        let size = |name: &str| positive(metadata, name);
        let fraction = |name: &str| metadata.f32(&key(name));

        // Every layer has tensors, so a larger count is wrong. Check before using it as a size.
        let layers = size("block_count")?;
        if layers > tensor_count {
            return Err(EngineError::invalid_artifact(format!(
                "the file claims {layers} layers but has {tensor_count} tensors"
            )));
        }
        let width = size("embedding_length")?;
        let heads = size("attention.head_count")?;
        let head_width = match metadata.get(&key("attention.key_length")) {
            Some(_) => size("attention.key_length")?,
            None => width / heads,
        };
        let settings = Self {
            width,
            vocabulary: size("vocab_size")?,
            context: size("context_length")?,
            norm_epsilon: fraction("attention.layer_norm_rms_epsilon")?,
            dense_layers: metadata.u64(&key("leading_dense_block_count"))? as usize,
            dense_width: size("feed_forward_length")?,
            heads,
            key_value_heads: metadata.u64_per_layer(&key("attention.head_count_kv"), layers)?,
            head_width,
            rotation_base: fraction("rope.freq_base")?,
            conv_length: size("shortconv.l_cache")?,
            experts: size("expert_count")?,
            experts_used: size("expert_used_count")?,
            expert_width: size("expert_feed_forward_length")?,
            expert_scale: match metadata.get(&key("expert_weights_scale")) {
                Some(_) => fraction("expert_weights_scale")?,
                None => 1.0,
            },
        };
        settings.check(metadata)?;
        Ok(settings)
    }

    fn check(&self, metadata: &Metadata) -> Result<()> {
        let router = metadata.u64(&key("expert_gating_func"))?;
        if router != SIGMOID_ROUTER {
            return Err(EngineError::unsupported(format!(
                "router type {router}, only sigmoid ({SIGMOID_ROUTER}) is known for {ARCHITECTURE}"
            )));
        }
        if metadata.get(&key("attention.value_length")).is_some()
            && positive(metadata, "attention.value_length")? != self.head_width
        {
            return Err(EngineError::unsupported(
                "key and value heads have different widths",
            ));
        }
        let fits = |ok: bool, what: &str| {
            if ok {
                Ok(())
            } else {
                Err(EngineError::invalid_artifact(what))
            }
        };
        fits(self.head_width.is_multiple_of(2), "the head width is odd")?;
        fits(
            self.key_value_heads
                .iter()
                .all(|&count| count == 0 || (self.heads as u64).is_multiple_of(count)),
            "the query heads cannot share the key/value heads evenly",
        )?;
        fits(self.experts > 1, "the model has fewer than two experts")?;
        fits(
            self.experts_used <= self.experts,
            "the model uses more experts than it has",
        )?;
        fits(
            self.norm_epsilon > 0.0 && self.rotation_base > 0.0,
            "the norm epsilon and the rotation base must be positive",
        )
    }
}

fn refuse_unknown_settings(metadata: &Metadata) -> Result<()> {
    let prefix = key("");
    let mut unknown: Vec<&str> = metadata
        .keys()
        .filter_map(|name| name.strip_prefix(&prefix))
        .filter(|name| !KNOWN_SETTINGS.contains(name))
        .collect();
    unknown.sort_unstable();
    match unknown.first() {
        None => Ok(()),
        Some(name) => Err(EngineError::unsupported(format!(
            "setting {} is not known",
            key(name)
        ))),
    }
}

fn positive(metadata: &Metadata, name: &str) -> Result<usize> {
    let key = key(name);
    // Sizes above 32 bits would overflow later products, and no real model comes close.
    match u32::try_from(metadata.u64(&key)?) {
        Ok(value) if value > 0 => Ok(value as usize),
        _ => Err(EngineError::invalid_artifact(format!(
            "metadata {key} is zero or too large"
        ))),
    }
}

fn key(name: &str) -> String {
    format!("{ARCHITECTURE}.{name}")
}
