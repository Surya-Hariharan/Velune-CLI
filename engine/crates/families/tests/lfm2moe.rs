//! The tiny model is described correctly, and changed copies of it are refused.

use artifacts::ModelFile;
use contracts::ErrorCode;
use families::{FeedForward, Mixer, read_model};
use fixtures::{save_bytes, tiny_model};

#[test]
fn the_tiny_model_is_described() {
    let file = ModelFile::open(&tiny_model()).unwrap();
    let model = read_model(&file).unwrap();
    assert_eq!((model.width, model.vocabulary, model.context), (16, 32, 64));
    assert!(model.output.is_none());

    let kinds: Vec<_> = model
        .layers
        .iter()
        .map(|layer| {
            let attention = matches!(layer.mixer, Mixer::Attention(_));
            let routed = matches!(layer.feed_forward, FeedForward::Routed(_));
            (attention, routed)
        })
        .collect();
    assert_eq!(
        kinds,
        [(false, false), (true, false), (true, true), (false, true)]
    );

    let FeedForward::Routed(routed) = &model.layers[2].feed_forward else {
        panic!("layer 2 is routed");
    };
    assert_eq!((routed.experts.len(), routed.used), (5, 2));
    assert_eq!(routed.experts[4].down.name, "blk.2.ffn_down_exps.weight[4]");
    assert_eq!(routed.experts[4].down.dims, [12, 16]);
}

/// Replaces text in the header with other text of the same length.
fn changed(from: &str, to: &str) -> contracts::EngineError {
    assert_eq!(from.len(), to.len());
    let mut bytes = std::fs::read(tiny_model()).unwrap();
    let at = bytes
        .windows(from.len())
        .position(|window| window == from.as_bytes())
        .unwrap();
    bytes[at..at + to.len()].copy_from_slice(to.as_bytes());
    let file = save_bytes(&bytes);
    read_model(&ModelFile::open(&file).unwrap()).unwrap_err()
}

#[test]
fn other_architectures_are_refused() {
    let mut bytes = fixtures::GgufWriter::default();
    bytes
        .meta("general.architecture", fixtures::Meta::Text("other"))
        .f32_tensor("a", &[1], &[0.0]);
    let file = bytes.save();
    let error = read_model(&ModelFile::open(&file).unwrap()).unwrap_err();
    assert_eq!(error.code, ErrorCode::Unsupported);
    assert!(error.message.contains("other"), "{error}");
}

#[test]
fn settings_and_tensors_nobody_understands_are_refused() {
    let error = changed(
        "lfm2moe.expert_weights_scale",
        "lfm2moe.expert_weights_other",
    );
    assert_eq!(error.code, ErrorCode::Unsupported);
    assert!(error.message.contains("expert_weights_other"), "{error}");

    let error = changed("blk.3.exp_probs_b.bias", "blk.9.exp_probs_b.bias");
    assert_eq!(error.code, ErrorCode::Unsupported);
    assert!(
        error.message.contains("blk.3.exp_probs_b.bias is missing"),
        "{error}"
    );
}
