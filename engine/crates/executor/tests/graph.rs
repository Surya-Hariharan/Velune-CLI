//! Runs the same small model on the processor and as a graph on the graphics card.
#![cfg(feature = "gpu")]

use artifacts::ModelFile;
use contracts::ErrorCode;
use executor::{Graph, Model};
use planner::{Limits, Workload};

const LIMITS: Limits = Limits {
    reserve_percent: 0,
    most: None,
};

fn workload(tokens_per_step: u64) -> Workload {
    Workload {
        context: 128,
        tokens_per_step,
        threads: rayon::current_num_threads() as u64,
    }
}

fn prompt() -> Vec<u32> {
    (0..60).map(|i| i * 37 % 96).collect()
}

/// The scores after each of `steps`.
fn on_processor(path: &std::path::Path, steps: &[&[u32]]) -> Vec<Vec<f32>> {
    let file = ModelFile::open(path).unwrap();
    let spec = families::read_model(&file).unwrap();
    let plan = planner::plan(&spec, &workload(64), 1 << 30).unwrap();
    let model = Model::load(file, plan, LIMITS).unwrap();
    let mut sequence = model.new_sequence(128).unwrap();
    let run = |step: &&[u32]| model.advance(&mut sequence, step, &mut ()).unwrap();
    steps.iter().map(run).collect()
}

fn assert_close(actual: &[f32], expected: &[f32]) {
    assert_eq!(actual.len(), expected.len());
    let largest = expected.iter().fold(0f32, |a, v| a.max(v.abs()));
    for (i, (a, e)) in actual.iter().zip(expected).enumerate() {
        assert!((a - e).abs() <= 2e-5 * largest, "{i}: {a} vs {e}");
    }
}

fn load(path: &std::path::Path, weights: u64) -> contracts::Result<Graph> {
    Graph::load(
        &ModelFile::open(path).unwrap(),
        workload(64),
        weights,
        LIMITS,
    )
}

#[test]
#[ignore = "requires a discrete GPU"]
fn the_graph_gives_the_scores_of_the_processor() {
    let path = fixtures::lfm2_moe().save();
    let tokens = prompt();
    // A long prompt, single tokens, and two more tokens at once.
    let steps = [
        &tokens[..50],
        &tokens[50..51],
        &tokens[51..52],
        &tokens[52..54],
        &tokens[54..55],
    ];
    let expected = on_processor(&path, &steps);
    // Everything fits, five of eight experts per layer fit, or two (once three).
    for (weights, slots) in [(64, 24), (7, 15), (4, 7)] {
        let graph = load(&path, weights << 20).unwrap();
        assert_eq!(graph.expert_stats().device_slots, slots);
        for _ in 0..2 {
            // The second text must not see anything of the first.
            let mut sequence = graph.new_sequence(55).unwrap();
            assert!(graph.new_sequence(1).is_err());
            for (step, expected) in steps.iter().zip(&expected) {
                assert_close(&graph.advance(&mut sequence, step).unwrap(), expected);
            }
            assert_eq!(sequence.length(), 55);
            let full = graph.advance(&mut sequence, &[1]).unwrap_err();
            assert_eq!(full.code, ErrorCode::ContextExceeded);
        }
        let stats = graph.expert_stats();
        assert_eq!(stats.misses == 0, slots == 24);
        assert_eq!(stats.device_uploads, stats.misses);
    }
}

#[test]
#[ignore = "requires a discrete GPU"]
fn a_model_that_does_not_fit_is_refused() {
    let path = fixtures::lfm2_moe().save();
    let error = load(&path, 3 << 20).err().unwrap();
    assert_eq!(error.code, ErrorCode::DoesNotFit);
    let other = fixtures::qwen3_moe().save();
    assert!(load(&other, 64 << 20).is_err());
}
