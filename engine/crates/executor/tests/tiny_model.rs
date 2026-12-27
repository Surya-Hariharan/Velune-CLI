//! Runs the tiny model and compares every stage with the results of `tools/tiny_model.py`.

use std::collections::BTreeMap;

use artifacts::ModelFile;
use contracts::{EngineError, ErrorCode, Result};
use executor::{Model, Observer};
use serde_json::Value;

struct Expected {
    prompt: Vec<u32>,
    stages: BTreeMap<String, Vec<f64>>,
    /// The scores after each token of the prompt.
    logits: Vec<Vec<f64>>,
}

fn expected() -> Expected {
    let json: Value = serde_json::from_str(fixtures::TINY_EXPECTED).unwrap();
    let numbers = |value: &Value| -> Vec<f64> {
        let list = value.as_array().unwrap();
        list.iter().map(|n| n.as_f64().unwrap()).collect()
    };
    Expected {
        prompt: numbers(&json["prompt"]).iter().map(|&n| n as u32).collect(),
        stages: json["stages"]
            .as_object()
            .unwrap()
            .iter()
            .map(|(name, values)| (name.clone(), numbers(values)))
            .collect(),
        logits: json["logits"]
            .as_array()
            .unwrap()
            .iter()
            .map(numbers)
            .collect(),
    }
}

#[test]
fn a_sequence_belongs_to_one_model_instance() {
    let first = load();
    let second = load();
    let mut sequence = first.new_sequence(8).unwrap();
    first.advance(&mut sequence, &[1, 2], &mut ()).unwrap();
    let err = second.advance(&mut sequence, &[3], &mut ()).unwrap_err();
    assert_eq!(err.code, ErrorCode::InvalidRequest);
    assert_eq!(sequence.length(), 2);
    assert!(first.new_sequence(1).is_err());
    let mut clean = second.new_sequence(8).unwrap();
    let expected = second.advance(&mut clean, &[1, 2, 3], &mut ()).unwrap();
    assert_eq!(
        first.advance(&mut sequence, &[3], &mut ()).unwrap(),
        expected
    );
    drop(sequence);
    assert!(first.new_sequence(1).is_ok());
}

#[test]
fn executor_enforces_planned_context_and_step_size() {
    let file = ModelFile::open(&fixtures::tiny_model()).unwrap();
    let spec = families::read_model(&file).unwrap();
    let budget =
        planner::plan_prompt(&spec, 4, 1, rayon::current_num_threads() as u64, 1 << 30).unwrap();
    let limits = planner::Limits {
        reserve_percent: Some(0),
        most: None,
    };
    let mut inconsistent = budget;
    inconsistent.working -= 1;
    assert!(
        Model::load(
            ModelFile::open(&fixtures::tiny_model()).unwrap(),
            inconsistent,
            limits
        )
        .is_err()
    );
    let model = Model::load(file, budget, limits).unwrap();
    assert!(model.new_sequence(8).is_err());
    let mut seq = model.new_sequence(4).unwrap();
    assert!(model.advance(&mut seq, &[1, 2, 3], &mut ()).is_err());
    assert_eq!(seq.length(), 0);
    assert_eq!(model.expert_stats().misses, 0);
    model.advance(&mut seq, &[1], &mut ()).unwrap();
}

fn load() -> Model {
    let file = ModelFile::open(&fixtures::tiny_model()).unwrap();
    let spec = families::read_model(&file).unwrap();
    let plan =
        planner::plan_prompt(&spec, 64, 16, rayon::current_num_threads() as u64, 1 << 30).unwrap();
    Model::load(
        file,
        plan,
        planner::Limits {
            reserve_percent: Some(0),
            most: None,
        },
    )
    .unwrap()
}

fn assert_close(name: &str, actual: &[f32], expected: &[f64]) {
    assert_eq!(actual.len(), expected.len(), "{name}");
    for (index, (actual, expected)) in actual.iter().zip(expected).enumerate() {
        let error = (f64::from(*actual) - expected).abs();
        assert!(
            error <= 1e-5 + 1e-4 * expected.abs(),
            "{name}[{index}] is {actual}, expected {expected}"
        );
    }
}

/// Compares each stage as it finishes, so the first wrong stage is the one reported.
struct CompareStages {
    expected: BTreeMap<String, Vec<f64>>,
}

impl Observer for CompareStages {
    fn stage(&mut self, layer: usize, name: &str, values: &[f32]) -> Result<()> {
        let name = format!("{layer}.{name}");
        let expected = self.expected.remove(&name).expect("an expected stage");
        assert_close(&name, values, &expected);
        Ok(())
    }
}

#[test]
fn every_stage_matches() {
    let expected = expected();
    let model = load();
    let mut sequence = model.new_sequence(16).unwrap();
    let mut compare = CompareStages {
        expected: expected.stages,
    };
    let logits = model
        .advance(&mut sequence, &expected.prompt, &mut compare)
        .unwrap();
    assert!(compare.expected.is_empty(), "stages that never ran");
    assert_close("logits", &logits, expected.logits.last().unwrap());
    assert_eq!(sequence.length(), expected.prompt.len());
}

#[test]
fn any_split_of_the_prompt_gives_the_same_scores() {
    let expected = expected();
    let model = load();
    for size in 1..expected.prompt.len() {
        let mut sequence = model.new_sequence(expected.prompt.len()).unwrap();
        for tokens in expected.prompt.chunks(size) {
            let logits = model.advance(&mut sequence, tokens, &mut ()).unwrap();
            let name = format!("{size} at a time, after {} tokens", sequence.length());
            assert_close(&name, &logits, &expected.logits[sequence.length() - 1]);
        }
    }
}

/// Stops the calculation at one stage.
struct StopAt(usize, &'static str);

impl Observer for StopAt {
    fn stage(&mut self, layer: usize, name: &str, _values: &[f32]) -> Result<()> {
        if (layer, name) == (self.0, self.1) {
            return Err(EngineError::new(ErrorCode::ExecutionFailed, "stopped"));
        }
        Ok(())
    }
}

#[test]
fn a_stopped_step_leaves_no_trace() {
    let expected = expected();
    let model = load();
    let (first, rest) = expected.prompt.split_at(2);
    let mut sequence = model.new_sequence(16).unwrap();
    model.advance(&mut sequence, first, &mut ()).unwrap();
    for stop in [
        StopAt(0, "mixer"),
        StopAt(1, "mixer"),
        StopAt(2, "chosen_experts"),
        StopAt(3, "feed_forward"),
    ] {
        let place = format!("layer {}: stopped", stop.0);
        let mut stop = stop;
        let error = model.advance(&mut sequence, rest, &mut stop).unwrap_err();
        assert_eq!(error.message, place);
        assert_eq!(sequence.length(), 2);
    }
    let logits = model.advance(&mut sequence, rest, &mut ()).unwrap();
    assert_close("logits", &logits, expected.logits.last().unwrap());
}

#[test]
fn a_text_goes_back_to_its_mark() {
    let expected = expected();
    let model = load();
    let (first, rest) = expected.prompt.split_at(2);
    let mut sequence = model.new_sequence(16).unwrap();
    assert!(model.rewind(&mut sequence).is_err());
    model.advance(&mut sequence, first, &mut ()).unwrap();
    model.mark(&mut sequence);
    for other in [&[][..], &[7], &[7, 8, 9]] {
        for token in other {
            model.advance(&mut sequence, &[*token], &mut ()).unwrap();
        }
        model.rewind(&mut sequence).unwrap();
        assert_eq!((sequence.length(), sequence.marked()), (2, Some(2)));
        let logits = model.advance(&mut sequence, rest, &mut ()).unwrap();
        assert_close("logits", &logits, expected.logits.last().unwrap());
    }
}

#[test]
fn wrong_requests_are_refused() {
    let model = load();
    assert!(model.new_sequence(0).is_err());
    assert!(model.new_sequence(65).is_err());

    let mut sequence = model.new_sequence(2).unwrap();
    let mut code = |tokens: &[u32]| {
        let result = model.advance(&mut sequence, tokens, &mut ());
        result.map(|_| ()).map_err(|error| error.code)
    };
    assert_eq!(code(&[]), Err(ErrorCode::InvalidRequest));
    assert_eq!(code(&[32]), Err(ErrorCode::InvalidRequest));
    assert_eq!(code(&[1, 2, 3]), Err(ErrorCode::ContextExceeded));
    assert_eq!(code(&[1, 2]), Ok(()));
    assert_eq!(code(&[3]), Err(ErrorCode::ContextExceeded));
}
