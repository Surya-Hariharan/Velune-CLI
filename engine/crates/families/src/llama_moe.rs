//! Full-attention, bias-free Llama and Qwen3 MoE with separate packed SwiGLU projections.
use crate::{
    AttentionSpec, DenseSpec, FeedForward, LayerSpec, Mixer, ModelSpec, RoutedSpec, binder::Binder,
};
use artifacts::{ModelFile, Value};
use contracts::{EngineError, Result};

const KEYS: &[&str] = &[
    "block_count",
    "context_length",
    "embedding_length",
    "vocab_size",
    "feed_forward_length",
    "attention.head_count",
    "attention.head_count_kv",
    "attention.layer_norm_rms_epsilon",
    "attention.key_length",
    "attention.value_length",
    "rope.dimension_count",
    "rope.freq_base",
    "expert_count",
    "expert_used_count",
    "expert_feed_forward_length",
    "expert_gating_func",
    "expert_weights_norm",
    "expert_weights_scale",
    "rope.scaling.type",
];

pub fn read(file: &ModelFile, architecture: &str) -> Result<ModelSpec> {
    let meta = &file.metadata;
    let qwen = architecture == "qwen3moe";
    let prefix = format!("{architecture}.");
    let setting = |key: &str| format!("{prefix}{key}");
    for key in meta.keys().filter_map(|k| k.strip_prefix(&prefix)) {
        if qwen
            && matches!(key, "expert_shared_count" | "leading_dense_block_count")
            && meta.u64(&setting(key))? == 0
        {
            continue;
        }
        if !KEYS.contains(&key) {
            return Err(EngineError::unsupported(format!(
                "unknown {architecture} setting {key}"
            )));
        }
    }
    let size = |name: &str| -> Result<usize> {
        let n = meta.u64(&setting(name))?;
        if !(1..=u64::from(u32::MAX)).contains(&n) {
            return Err(EngineError::invalid_artifact(format!("invalid {name}")));
        }
        Ok(n as usize)
    };
    if meta.get(&setting("expert_count")).is_none() {
        return Err(EngineError::unsupported("expected a routed model"));
    }
    let width = size("embedding_length")?;
    let context = size("context_length")?;
    let count = size("expert_count")?;
    let used = size("expert_used_count")?;
    let blocks = size("block_count")?;
    let heads = size("attention.head_count")?;
    let kv = if meta.get(&setting("attention.head_count_kv")).is_some() {
        size("attention.head_count_kv")?
    } else {
        heads
    };
    let inner = if meta.get(&setting("expert_feed_forward_length")).is_some() {
        size("expert_feed_forward_length")?
    } else {
        size("feed_forward_length")?
    };
    if count < 2
        || used > count
        || !width.is_multiple_of(heads)
        || !heads.is_multiple_of(kv)
        || blocks > file.tensors().len() / 10
        || blocks as u64 * count as u64 > 262144
    {
        return Err(EngineError::invalid_artifact(
            "invalid routed layer or head counts",
        ));
    }
    let head_width = if qwen {
        size("attention.key_length")?
    } else {
        width / heads
    };
    let query_width = heads
        .checked_mul(head_width)
        .filter(|&n| n <= 131072)
        .ok_or_else(|| EngineError::unsupported("attention projection too wide"))?;
    if qwen
        && (meta.get(&setting("expert_feed_forward_length")).is_none()
            || meta.get(&setting("rope.freq_base")).is_none())
    {
        return Err(EngineError::unsupported(
            "Qwen3 MoE requires explicit expert width and rotary base",
        ));
    }
    for name in [
        "attention.key_length",
        "attention.value_length",
        "rope.dimension_count",
    ] {
        if meta.get(&setting(name)).is_some() && size(name)? != head_width {
            return Err(EngineError::unsupported(
                "partial rotation or unequal heads",
            ));
        }
    }
    let norm_epsilon = meta.f32(&setting("attention.layer_norm_rms_epsilon"))?;
    let rotation_base = if meta.get(&setting("rope.freq_base")).is_some() {
        meta.f32(&setting("rope.freq_base"))?
    } else {
        10000.0
    };
    if !head_width.is_multiple_of(2)
        || !rotation_base.is_finite()
        || rotation_base <= 0.0
        || !norm_epsilon.is_finite()
        || norm_epsilon <= 0.0
    {
        return Err(EngineError::invalid_artifact(
            "invalid head width, rotation or epsilon",
        ));
    }
    if (meta.get(&setting("rope.scaling.type")).is_some()
        && meta.text(&setting("rope.scaling.type"))? != "none")
        || (meta.get(&setting("expert_gating_func")).is_some()
            && meta.u64(&setting("expert_gating_func"))? != 1)
        || !matches!(
            meta.get(&setting("expert_weights_norm")),
            None | Some(Value::Bool(true))
        )
        || (meta.get(&setting("expert_weights_scale")).is_some()
            && meta.f32(&setting("expert_weights_scale"))? != 1.0)
    {
        return Err(EngineError::unsupported(
            "unsupported rotary or expert weighting variant",
        ));
    }
    // Do not allow dimensions to overflow the history and scratch calculations.
    if width > 131072 || context > 16777216 || inner > 1048576 || count > 4096 {
        return Err(EngineError::unsupported(
            "model dimensions exceed the supported profile",
        ));
    }
    let vocabulary = match meta.get(&setting("vocab_size")) {
        Some(_) => size("vocab_size")?,
        None => meta.list("tokenizer.ggml.tokens")?.len(),
    };
    if vocabulary == 0
        || (meta.get("tokenizer.ggml.tokens").is_some()
            && meta.list("tokenizer.ggml.tokens")?.len() != vocabulary)
    {
        return Err(EngineError::invalid_artifact(
            "inconsistent vocabulary size",
        ));
    }
    let mut binder = Binder::new(file);
    let embedding = binder.tensor("token_embd.weight", &[width, vocabulary])?;
    let output_norm = binder.tensor("output_norm.weight", &[width])?;
    let output = binder.optional("output.weight", &[width, vocabulary])?;
    let mut layers = Vec::with_capacity(blocks);
    for index in 0..blocks {
        let mut matrix = |part: &str, shape: &[usize]| {
            binder.tensor(&format!("blk.{index}.{part}.weight"), shape)
        };
        let mixer_norm = matrix("attn_norm", &[width])?;
        let mixer = Mixer::Attention(AttentionSpec {
            heads,
            key_value_heads: kv,
            head_width,
            rotation_base,
            query: matrix("attn_q", &[width, query_width])?,
            key: matrix("attn_k", &[width, head_width * kv])?,
            value: matrix("attn_v", &[width, head_width * kv])?,
            output: matrix("attn_output", &[query_width, width])?,
            head_norms: if qwen {
                Some((
                    matrix("attn_q_norm", &[head_width])?,
                    matrix("attn_k_norm", &[head_width])?,
                ))
            } else {
                None
            },
        });
        let feed_forward_norm = matrix("ffn_norm", &[width])?;
        let router = matrix("ffn_gate_inp", &[width, count])?;
        let gate = matrix("ffn_gate_exps", &[width, inner, count])?;
        let up = matrix("ffn_up_exps", &[width, inner, count])?;
        let down = matrix("ffn_down_exps", &[inner, width, count])?;
        let experts = (0..count as u64)
            .map(|i| {
                Ok(DenseSpec {
                    gate: gate.slice(i)?,
                    up: up.slice(i)?,
                    down: down.slice(i)?,
                })
            })
            .collect::<Result<Vec<_>>>()?;
        let feed_forward = FeedForward::Routed(RoutedSpec {
            router,
            selection_bias: None,
            used,
            scale: 1.0,
            experts,
        });
        layers.push(LayerSpec {
            mixer_norm,
            mixer,
            feed_forward_norm,
            feed_forward,
        });
    }
    binder.finish()?;
    Ok(ModelSpec {
        width,
        vocabulary,
        context,
        norm_epsilon,
        embedding,
        output_norm,
        output,
        layers,
    })
}
