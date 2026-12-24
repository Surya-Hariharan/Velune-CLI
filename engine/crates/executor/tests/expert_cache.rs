//! The cache keeps its limit and never changes a result.

use artifacts::ModelFile;
use contracts::ErrorCode;
use executor::{ExpertStats, Model};

const TOKENS: &[u32] = &[1, 7, 9, 7, 30, 2, 11, 1, 7, 9, 28, 3];
/// Three F32 matrices of 12 x 16.
const EXPERT_BYTES: u64 = 3 * 12 * 16 * 4;
/// Two layers with five experts each.
const ALL_EXPERTS: u64 = 10 * EXPERT_BYTES;

fn load(bytes: u64) -> contracts::Result<Model> {
    load_batch(bytes, 1)
}
fn load_batch(bytes: u64, step: u64) -> contracts::Result<Model> {
    let file = ModelFile::open(&fixtures::tiny_model())?;
    let spec = families::read_model(&file)?;
    let mut plan = planner::plan_prompt(
        &spec,
        TOKENS.len() as u64,
        step,
        rayon::current_num_threads() as u64,
        1 << 30,
    )?;
    plan.experts = bytes;
    Model::load(
        file,
        plan,
        planner::Limits {
            reserve_percent: 0,
            most: None,
        },
    )
}

/// The scores after every token, read one at a time.
fn run(expert_memory: u64) -> (Vec<Vec<f32>>, ExpertStats) {
    let model = load(expert_memory).unwrap();
    let mut sequence = model.new_sequence(TOKENS.len()).unwrap();
    let scores = TOKENS
        .iter()
        .map(|&token| model.advance(&mut sequence, &[token], &mut ()).unwrap())
        .collect();
    (scores, model.expert_stats())
}

#[test]
fn the_size_of_the_cache_never_changes_a_score() {
    let (expected, everything) = run(ALL_EXPERTS);
    // Two experts for each token in both layers.
    let lookups = 4 * TOKENS.len() as u64;
    assert_eq!(everything.hits + everything.misses, lookups);
    assert!(everything.misses <= 10, "each expert is read at most once");

    let mut previous_misses = u64::MAX;
    for experts in [1, 2, 3, 5, 9] {
        let limit = experts * EXPERT_BYTES;
        let (scores, stats) = run(limit);
        assert_eq!(scores, expected, "room for {experts} experts");
        assert_eq!(stats.hits + stats.misses, lookups);
        assert_eq!(stats.bytes_read, stats.misses * EXPERT_BYTES);
        assert!(stats.peak_bytes <= limit, "{stats:?}");
        assert!(stats.misses <= previous_misses, "more room, fewer reads");
        previous_misses = stats.misses;
    }
}

#[test]
fn a_partly_used_expert_place_stays_empty() {
    let (_, stats) = run(2 * EXPERT_BYTES + EXPERT_BYTES / 2);
    assert_eq!(stats.peak_bytes, 2 * EXPERT_BYTES);
}

#[test]
fn a_cache_smaller_than_one_expert_is_refused() {
    let error = load(EXPERT_BYTES - 1).err().unwrap();
    assert_eq!(error.code, ErrorCode::DoesNotFit);
}

#[cfg(feature = "gpu")]
#[test]
#[ignore = "requires a discrete GPU"]
fn mixed_device_execution_matches_cpu_and_respects_both_limits() {
    let (expected, _) = run(ALL_EXPERTS);
    let model = load(2 * EXPERT_BYTES).unwrap();
    assert!(model.enable_gpu(EXPERT_BYTES - 1).is_err());
    model.enable_gpu(2 * EXPERT_BYTES).unwrap();
    assert!(model.enable_gpu(EXPERT_BYTES).is_err());
    let mut sequence = model.new_sequence(TOKENS.len()).unwrap();
    for (&token, scores) in TOKENS.iter().zip(expected) {
        let actual = model.advance(&mut sequence, &[token], &mut ()).unwrap();
        for (a, b) in actual.iter().zip(scores) {
            assert!((a - b).abs() < 1e-4, "{a} vs {b}");
        }
    }
    let stats = model.expert_stats();
    assert_eq!(stats.device_bytes, 2 * EXPERT_BYTES);
    assert!(stats.peak_bytes <= 2 * EXPERT_BYTES);
    assert!(stats.device_hits > 0);
    assert_eq!(stats.device_forwards, stats.device_hits + 2);
    assert_eq!(stats.hits + stats.misses, 4 * TOKENS.len() as u64);
}

#[test]
fn bounded_parallel_reads_preserve_prompt_scores() {
    let prompt = |model: &Model| {
        let mut seq = model.new_sequence(TOKENS.len()).unwrap();
        model.advance(&mut seq, TOKENS, &mut ()).unwrap()
    };
    let reference = load_batch(ALL_EXPERTS, TOKENS.len() as u64).unwrap();
    reference.set_prefetch(false);
    let expected = prompt(&reference);
    for slots in [1, 2, 3, 5] {
        let model = load_batch(slots * EXPERT_BYTES, TOKENS.len() as u64).unwrap();
        assert!(model.set_prefetch_depth(5).is_err());
        model.set_prefetch_depth(4).unwrap();
        assert_eq!(prompt(&model), expected);
        let stats = model.expert_stats();
        assert!(stats.peak_bytes <= slots * EXPERT_BYTES);
        assert!(stats.prefetch_peak < slots as usize);
        assert_eq!(stats.prefetch_failures, 0);
        if slots == 5 {
            assert!(stats.prefetch_peak >= 2);
        }
    }
}

#[test]
fn read_ahead_uses_cache_space_and_preserves_scores() {
    let (expected, single) = run(EXPERT_BYTES);
    assert_eq!(single.prefetch_reads, 0);
    let (scores, overlapped) = run(2 * EXPERT_BYTES);
    assert_eq!(scores, expected);
    assert!(overlapped.prefetch_reads > 0);
    assert!(overlapped.peak_bytes <= 2 * EXPERT_BYTES);
    let model = load(2 * EXPERT_BYTES).unwrap();
    model.set_prefetch(false);
    let mut sequence = model.new_sequence(TOKENS.len()).unwrap();
    for (&token, scores) in TOKENS.iter().zip(expected) {
        assert_eq!(
            model.advance(&mut sequence, &[token], &mut ()).unwrap(),
            scores
        );
    }
    assert_eq!(model.expert_stats().prefetch_reads, 0);
}

#[cfg(feature = "gpu")]
#[test]
#[ignore = "requires a discrete GPU"]
fn new_experts_share_submissions_without_counting_as_hits() {
    let model = load_batch(ALL_EXPERTS, 12).unwrap();
    model.enable_gpu(ALL_EXPERTS).unwrap();
    let mut seq = model.new_sequence(TOKENS.len()).unwrap();
    let scores = model.advance(&mut seq, TOKENS, &mut ()).unwrap();
    let stats = model.expert_stats();
    assert_eq!(stats.hits, 0);
    assert_eq!(stats.device_hits, 0);
    assert_eq!(stats.device_forwards, stats.misses);
    assert!(stats.device_submissions < stats.device_forwards);
    let cpu = load_batch(ALL_EXPERTS, 12).unwrap();
    let mut reference = cpu.new_sequence(TOKENS.len()).unwrap();
    let expected = cpu.advance(&mut reference, TOKENS, &mut ()).unwrap();
    assert!(
        scores
            .iter()
            .zip(expected)
            .all(|(a, b)| (a - b).abs() < 1e-4)
    );
}

#[cfg(feature = "gpu")]
#[test]
#[ignore = "requires a discrete GPU"]
fn cpu_prompt_can_seed_gpu_without_running_cold_rows_there() {
    let cpu = load_batch(ALL_EXPERTS, 6).unwrap();
    let mut reference = cpu.new_sequence(TOKENS.len()).unwrap();
    let expected = cpu.advance(&mut reference, &TOKENS[..6], &mut ()).unwrap();
    for policy in [
        executor::Placement::PromptCpu,
        executor::Placement::Adaptive,
        executor::Placement::Prompt,
    ] {
        let model = load_batch(2 * EXPERT_BYTES, 6).unwrap();
        model.enable_gpu(2 * EXPERT_BYTES).unwrap();
        model.set_placement(policy);
        let mut seq = model.new_sequence(TOKENS.len()).unwrap();
        let actual = model.advance(&mut seq, &TOKENS[..6], &mut ()).unwrap();
        let stats = model.expert_stats();
        assert_eq!(stats.device_uploads, 2);
        assert_eq!(stats.gpu.pending_weight_bytes, 0);
        assert!(stats.gpu.peak_pending_weight_bytes <= kernels::gpu::UPLOAD_BATCH);
        if policy != executor::Placement::Prompt {
            assert_eq!(stats.gpu.upload_flushes, 2);
        }
        assert_eq!(stats.gpu_expert_rows + stats.cpu_expert_rows, 24);
        assert_eq!(
            stats.gpu_expert_rows == 0,
            policy != executor::Placement::Prompt
        );
        assert!(
            actual
                .iter()
                .zip(&expected)
                .all(|(a, b)| (a - b).abs() < 1e-4)
        );
        drop(seq);
        let mut second = model.new_sequence(TOKENS.len()).unwrap();
        let warm = model.advance(&mut second, &TOKENS[..6], &mut ()).unwrap();
        assert!(
            warm.iter()
                .zip(&expected)
                .all(|(a, b)| (a - b).abs() < 1e-4)
        );
        assert_eq!(model.expert_stats().device_hits, 2);
        assert_eq!(model.expert_stats().device_uploads, 2);
    }
}
