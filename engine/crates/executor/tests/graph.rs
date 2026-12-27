//! Runs the same small model on the processor and as a graph on the graphics card.
#![cfg(feature = "gpu")]

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use artifacts::ModelFile;
use contracts::ErrorCode;
use executor::{Graph, Model};
use planner::{Limits, Workload};

const LIMITS: Limits = Limits {
    reserve_percent: Some(0),
    most: None,
};

fn workload(tokens_per_step: u64) -> Workload {
    Workload {
        context: 512,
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
    let mut sequence = model.new_sequence(512).unwrap();
    let run = |step: &&[u32]| model.advance(&mut sequence, step, &mut ()).unwrap();
    steps.iter().map(run).collect()
}

fn assert_close(actual: &[f32], expected: &[f32]) {
    assert_eq!(actual.len(), expected.len());
    let largest = expected.iter().fold(0f32, |a, v| a.max(v.abs()));
    for (i, (a, e)) in actual.iter().zip(expected).enumerate() {
        // The attention's history is rounded to 16 bits, which is up to 1.5e-5 of its largest value.
        assert!((a - e).abs() <= 4e-5 * largest, "{i}: {a} vs {e}");
    }
}

fn load(path: &std::path::Path, most: Option<u64>) -> contracts::Result<Graph> {
    Graph::load(&ModelFile::open(path).unwrap(), workload(64), most, LIMITS)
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
    // Everything fits, with a limit and without. Then five of eight experts per layer fit, two
    // (once three), or one (once two).
    for (most, slots) in [
        (Some(64), 24),
        (None, 24),
        (Some(7), 15),
        (Some(4), 7),
        (Some(3), 4),
    ] {
        let graph = load(&path, most.map(|mib| mib << 20)).unwrap();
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
        let complete = slots == 24;
        assert!(stats.device_buffers > stats.device_bytes);
        assert!(stats.device_free_low.unwrap() >= stats.device_plan.initial.unwrap().reserve());
        assert_eq!(stats.device_submissions, stats.gpu.submissions);
        if complete {
            // Two prompts each need three router readbacks and one final read.
            // Three single tokens each need one final read. Repeat for the second text.
            assert_eq!(stats.gpu.readbacks, 2 * (2 * 4 + 3));
            assert!(stats.device_submissions >= stats.gpu.readbacks + 2 * 2 * 3);
        }
        if stats.gpu.detailed {
            let g = stats.gpu;
            assert_eq!(g.matrix + g.routing + g.attention + g.other, g.shaders);
            assert!(!g.matrix.is_zero() && !g.attention.is_zero() && !g.routing.is_zero());
        }
        assert_eq!(stats.misses == 0, complete);
        assert_eq!(stats.device_uploads == 0, complete);
        // The processor runs the experts of single tokens that have no slot.
        assert_eq!(stats.cpu_expert_rows == 0, complete);
        assert_eq!(stats.hits == stats.device_hits, complete);
        assert_eq!(stats.limit_bytes == 0, complete);
        assert!(stats.peak_bytes <= stats.limit_bytes);
    }
}

/// Qwen3 and Llama have routers without a bias, so the processor always chooses the experts.
#[test]
#[ignore = "requires a discrete GPU"]
fn models_with_only_attention_give_the_scores_of_the_processor() {
    let tokens = prompt();
    let steps = [
        &tokens[..50],
        &tokens[50..51],
        &tokens[51..52],
        &tokens[52..60],
    ];
    for arch in ["qwen3moe", "llama"] {
        let path = fixtures::attention_moe(arch).save();
        let expected = on_processor(&path, &steps);
        for (most, complete) in [(None, true), (Some(7), false), (Some(3), false)] {
            let graph = load(&path, most.map(|mib| mib << 20)).unwrap();
            let mut sequence = graph.new_sequence(60).unwrap();
            for (step, expected) in steps.iter().zip(&expected) {
                assert_close(&graph.advance(&mut sequence, step).unwrap(), expected);
            }
            let stats = graph.expert_stats();
            assert_eq!(stats.device_slots == 24, complete);
            assert_eq!(stats.misses == 0, complete);
            assert_eq!(stats.cpu_expert_rows == 0, complete);
            // Three experts for each token and layer.
            assert_eq!(stats.cpu_expert_rows + stats.gpu_expert_rows, 60 * 3 * 3);
        }
    }
}

#[test]
#[ignore = "requires a discrete GPU"]
fn a_long_step_gives_the_scores_of_the_processor() {
    let path = fixtures::lfm2_moe().save();
    // These jobs do not fit into one submission.
    let tokens: Vec<u32> = (0..512).map(|i| i * i % 89).collect();
    let steps: Vec<&[u32]> = tokens.chunks(64).collect();
    let expected = on_processor(&path, &steps);
    for most in [None, Some(4 << 20)] {
        let file = ModelFile::open(&path).unwrap();
        let graph = Graph::load(&file, workload(512), most, LIMITS).unwrap();
        assert_eq!(graph.plan().workload.tokens_per_step, 512);
        let mut sequence = graph.new_sequence(512).unwrap();
        let scores = graph.advance(&mut sequence, &tokens).unwrap();
        assert_close(&scores, &expected[7]);
    }
}

#[test]
#[ignore = "requires a discrete GPU"]
fn a_text_goes_back_to_its_mark() {
    let path = fixtures::lfm2_moe().save();
    let tokens = prompt();
    let expected = on_processor(&path, &[&tokens[..20], &tokens[40..43], &tokens[43..44]]);
    for most in [None, Some(7 << 20), Some(4 << 20)] {
        let graph = load(&path, most).unwrap();
        let mut sequence = graph.new_sequence(60).unwrap();
        assert!(graph.rewind(&mut sequence).is_err());
        graph.advance(&mut sequence, &tokens[..20]).unwrap();
        graph.mark(&mut sequence).unwrap();
        // The states change places with every step, so odd and even numbers of steps differ.
        for steps in 0..4 {
            for step in 0..steps {
                graph.advance(&mut sequence, &tokens[step..=step]).unwrap();
            }
            let stop = Arc::new(AtomicBool::new(true));
            sequence.stop_on(stop.clone());
            let stopped = graph.advance(&mut sequence, &tokens[..5]).unwrap_err();
            assert_eq!(stopped.code, ErrorCode::Cancelled);
            stop.store(false, Ordering::Relaxed);

            graph.rewind(&mut sequence).unwrap();
            assert_eq!((sequence.length(), sequence.marked()), (20, Some(20)));
            for (step, expected) in [&tokens[40..43], &tokens[43..44]]
                .iter()
                .zip(&expected[1..])
            {
                assert_close(&graph.advance(&mut sequence, step).unwrap(), expected);
            }
        }
    }
}

#[test]
#[ignore = "requires a discrete GPU"]
fn a_model_that_does_not_fit_is_refused() {
    let path = fixtures::lfm2_moe().save();
    let error = load(&path, Some(2 << 20)).err().unwrap();
    assert_eq!(error.code, ErrorCode::DoesNotFit);
    // The shaders need wider matrices than this model has.
    let path = fixtures::qwen3_moe().save();
    let narrow = ModelFile::open(&path).unwrap();
    let workload = Workload {
        context: 16,
        ..workload(8)
    };
    let error = Graph::load(&narrow, workload, None, LIMITS).err().unwrap();
    assert_eq!(error.code, ErrorCode::Unsupported);
}

#[test]
#[ignore = "requires a discrete GPU with temperature readings"]
fn guarded_streaming_keeps_the_processor_scores() {
    let path = fixtures::lfm2_moe().save();
    let tokens = prompt();
    let steps = [&tokens[..50], &tokens[50..51]];
    let expected = on_processor(&path, &steps);
    let file = ModelFile::open(&path).unwrap();
    let graph = Graph::load_with_guard(&file, workload(64), Some(4 << 20), LIMITS, true).unwrap();
    let mut sequence = graph.new_sequence(64).unwrap();
    for (step, expected) in steps.iter().zip(expected) {
        assert_close(&graph.advance(&mut sequence, step).unwrap(), &expected);
    }
    let stats = graph.expert_stats();
    assert!(matches!(stats.peak_gpu_c, Some(1..=74)));
    assert!(stats.misses > 0);
}
