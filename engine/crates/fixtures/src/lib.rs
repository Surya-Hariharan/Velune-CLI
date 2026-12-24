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

/// Four LFM2 layers of random weights, wide enough for the device's shaders: a dense layer with a
/// short convolution, then routed layers with attention, a short convolution and attention.
pub fn lfm2_moe() -> GgufWriter {
    const WIDTH: u64 = 128;
    const INNER: u64 = 256;
    const EXPERTS: u64 = 8;
    let mut file = GgufWriter::default();
    file.meta("general.architecture", Meta::Text("lfm2moe"));
    for (name, size) in [
        ("embedding_length", WIDTH as u32),
        ("block_count", 4),
        ("context_length", 512),
        ("attention.head_count", 2),
        ("vocab_size", 96),
        ("feed_forward_length", INNER as u32),
        ("expert_feed_forward_length", INNER as u32),
        ("expert_count", EXPERTS as u32),
        ("expert_used_count", 2),
        ("expert_gating_func", 2),
        ("leading_dense_block_count", 1),
        ("shortconv.l_cache", 3),
    ] {
        file.meta(format!("lfm2moe.{name}"), Meta::U32(size));
    }
    for (name, value) in [
        ("attention.layer_norm_rms_epsilon", 1e-5),
        ("rope.freq_base", 1e6),
        ("expert_weights_scale", 1.5),
    ] {
        file.meta(format!("lfm2moe.{name}"), Meta::F32(value));
    }
    let shared_heads = Meta::U32List(vec![0, 1, 0, 1]);
    file.meta("lfm2moe.attention.head_count_kv", shared_heads);

    let mut state = 7u32;
    let mut add = |name: String, dims: &[u64], center: f32, spread: f32| {
        let values: Vec<f32> = (0..dims.iter().product())
            .map(|_| {
                state = state.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
                center + spread * ((state >> 8) as f32 / 8_388_608.0 - 1.0)
            })
            .collect();
        file.f32_tensor(&name, dims, &values);
    };
    add("token_embd.weight".into(), &[WIDTH, 96], 0.0, 1.0);
    add("token_embd_norm.weight".into(), &[WIDTH], 1.0, 0.3);
    for layer in 0..4 {
        let mut add = |name: &str, dims: &[u64], center, spread| {
            add(format!("blk.{layer}.{name}"), dims, center, spread);
        };
        add("attn_norm.weight", &[WIDTH], 1.0, 0.3);
        add("ffn_norm.weight", &[WIDTH], 1.0, 0.3);
        if layer % 2 == 0 {
            add("shortconv.in_proj.weight", &[WIDTH, 3 * WIDTH], 0.0, 0.1);
            add("shortconv.conv.weight", &[3, WIDTH], 0.0, 1.0);
            add("shortconv.out_proj.weight", &[WIDTH, WIDTH], 0.0, 0.1);
        } else {
            add("attn_q.weight", &[WIDTH, WIDTH], 0.0, 0.1);
            add("attn_k.weight", &[WIDTH, WIDTH / 2], 0.0, 0.1);
            add("attn_v.weight", &[WIDTH, WIDTH / 2], 0.0, 0.1);
            add("attn_output.weight", &[WIDTH, WIDTH], 0.0, 0.1);
            add("attn_q_norm.weight", &[WIDTH / 2], 1.0, 0.3);
            add("attn_k_norm.weight", &[WIDTH / 2], 1.0, 0.3);
        }
        if layer == 0 {
            add("ffn_gate.weight", &[WIDTH, INNER], 0.0, 0.1);
            add("ffn_up.weight", &[WIDTH, INNER], 0.0, 0.1);
            add("ffn_down.weight", &[INNER, WIDTH], 0.0, 0.1);
        } else {
            add("ffn_gate_exps.weight", &[WIDTH, INNER, EXPERTS], 0.0, 0.1);
            add("ffn_up_exps.weight", &[WIDTH, INNER, EXPERTS], 0.0, 0.1);
            add("ffn_down_exps.weight", &[INNER, WIDTH, EXPERTS], 0.0, 0.1);
            add("ffn_gate_inp.weight", &[WIDTH, EXPERTS], 0.0, 0.1);
            add("exp_probs_b.bias", &[EXPERTS], 0.0, 0.05);
        }
    }
    file
}
