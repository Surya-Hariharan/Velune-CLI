//! Writes small model files for tests. The engine itself never uses this crate.

mod gguf_writer;

pub use gguf_writer::{GgufWriter, Meta, save_bytes};

/// A complete tiny model. `tools/tiny_model.py` writes it together with its expected results.
pub fn tiny_model() -> std::path::PathBuf {
    std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("data/tiny.gguf")
}

/// The result of every stage of the tiny model for one prompt, as JSON.
pub const TINY_EXPECTED: &str = include_str!("../data/tiny.expected.json");

/// One GQA layer with three experts and tied input/output weights. The attention
/// output and expert projections are zero, so the residual is known analytically.
pub fn llama_moe() -> GgufWriter {
    routed("llama")
}

pub fn qwen3_moe() -> GgufWriter {
    routed("qwen3moe")
}

fn routed(arch: &'static str) -> GgufWriter {
    let mut file = GgufWriter::default();
    file.meta("general.architecture", Meta::Text(arch)).meta(
        format!("{arch}.attention.layer_norm_rms_epsilon"),
        Meta::F32(0.00001),
    );
    if arch == "qwen3moe" {
        file.meta("qwen3moe.attention.key_length", Meta::U32(2))
            .meta("qwen3moe.expert_feed_forward_length", Meta::U32(4))
            .meta("qwen3moe.rope.freq_base", Meta::F32(1000000.0))
            .f32_tensor("blk.0.attn_q_norm.weight", &[2], &[1.; 2])
            .f32_tensor("blk.0.attn_k_norm.weight", &[2], &[1.; 2]);
    }
    for (name, size) in [
        ("embedding_length", 4),
        ("block_count", 1),
        ("context_length", 16),
        ("attention.head_count", 2),
        ("attention.head_count_kv", 1),
        ("vocab_size", 3),
        ("feed_forward_length", 4),
        ("expert_count", 3),
        ("expert_used_count", 2),
    ] {
        file.meta(format!("{arch}.{name}"), Meta::U32(size));
    }
    file.f32_tensor(
        "token_embd.weight",
        &[4, 3],
        &[1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.],
    )
    .f32_tensor("output_norm.weight", &[4], &[1.; 4])
    .f32_tensor("blk.0.attn_norm.weight", &[4], &[1.; 4])
    .f32_tensor("blk.0.ffn_norm.weight", &[4], &[1.; 4])
    .f32_tensor("blk.0.attn_q.weight", &[4, 4], &[0.; 16])
    .f32_tensor("blk.0.attn_k.weight", &[4, 2], &[0.; 8])
    .f32_tensor("blk.0.attn_v.weight", &[4, 2], &[0.; 8])
    .f32_tensor("blk.0.attn_output.weight", &[4, 4], &[0.; 16])
    .f32_tensor(
        "blk.0.ffn_gate_inp.weight",
        &[4, 3],
        &[0., 0., 0., 0., 1., 1., 1., 1., -1., -1., -1., -1.],
    );
    for part in ["gate", "up", "down"] {
        file.f32_tensor(
            &format!("blk.0.ffn_{part}_exps.weight"),
            &[4, 4, 3],
            &[0.; 48],
        );
    }
    file
}
