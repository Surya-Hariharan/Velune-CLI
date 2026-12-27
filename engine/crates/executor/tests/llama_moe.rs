use artifacts::ModelFile;
use contracts::{ErrorCode, Result};
use executor::{Model, Observer};

#[derive(Default)]
struct Route {
    chosen: Vec<f32>,
    weights: Vec<f32>,
}

impl Observer for Route {
    fn stage(&mut self, _layer: usize, name: &str, values: &[f32]) -> Result<()> {
        match name {
            "chosen_experts" => self.chosen.extend_from_slice(values),
            "expert_weights" => self.weights.extend_from_slice(values),
            _ => {}
        }
        Ok(())
    }
}

#[test]
fn selected_softmax_and_tied_logits() -> Result<()> {
    check_residual(fixtures::llama_moe())
}

#[test]
fn qwen3_selected_softmax_and_tied_logits() -> Result<()> {
    check_residual(fixtures::qwen3_moe())
}

#[test]
fn qwen3_rejects_shared_experts_and_partial_rotation() {
    for setting in [
        "expert_shared_count",
        "rope.dimension_count",
        "attention.value_length",
    ] {
        let path = fixtures::qwen3_moe()
            .meta(format!("qwen3moe.{setting}"), fixtures::Meta::U32(1))
            .save();
        let file = ModelFile::open(&path).unwrap();
        assert_eq!(
            families::read_model(&file).unwrap_err().code,
            ErrorCode::Unsupported
        );
    }
}

fn check_residual(model: fixtures::GgufWriter) -> Result<()> {
    let path = model.save();
    let file = ModelFile::open(&path)?;
    let spec = families::read_model(&file)?;
    let plan = planner::plan_prompt(&spec, 8, 2, rayon::current_num_threads() as u64, 1 << 30)?;
    let model = Model::load(
        file,
        plan,
        planner::Limits {
            reserve_percent: Some(0),
            most: None,
        },
    )?;
    let mut seq = model.new_sequence(8)?;
    let mut route = Route::default();
    let logits = model.advance(&mut seq, &[1, 2], &mut route)?;
    assert_eq!(route.chosen, [1., 0., 1., 0.]);
    let score = 1.0 / (0.25_f32 + 0.00001).sqrt();
    let prob = 1.0 / (1.0 + (-score).exp());
    assert!((route.weights[0] - prob).abs() < 1e-6);
    assert!((route.weights[1] - (1.0 - prob)).abs() < 1e-6);
    assert_eq!(logits, [0., 0., score]);
    Ok(())
}

#[test]
fn rejects_sliding_window_and_scaled_rope() {
    for name in [
        "llama.attention.sliding_window",
        "llama.rope.scaling.factor",
    ] {
        let path = fixtures::llama_moe()
            .meta(name, fixtures::Meta::U32(4))
            .save();
        let file = ModelFile::open(&path).unwrap();
        assert_eq!(
            families::read_model(&file).unwrap_err().code,
            ErrorCode::Unsupported
        );
    }
}
