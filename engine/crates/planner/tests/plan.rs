//! Sizes calculated by hand, and the exact border between "fits" and "does not fit".

use artifacts::ModelFile;
use contracts::ErrorCode;
use families::ModelSpec;
use planner::{Limits, Memory, Plan, Workload, plan};

const GIB: u64 = 1 << 30;
/// Three F32 matrices of 12 x 16.
const EXPERT: u64 = 3 * 12 * 16 * 4;
const ALL_EXPERTS: u64 = 10 * EXPERT;
const WORKLOAD: Workload = Workload {
    context: 20,
    tokens_per_step: 4,
    threads: 2,
};

/// The file's description and the size of all its tensors.
fn tiny() -> (ModelSpec, u64) {
    let file = ModelFile::open(&fixtures::tiny_model()).unwrap();
    let all = file.tensors().map(|tensor| tensor.bytes).sum();
    (families::read_model(&file).unwrap(), all)
}

/// A plan with room for exactly one expert.
fn smallest(spec: &ModelSpec) -> Plan {
    let everything = plan(spec, &WORKLOAD, GIB).unwrap();
    Plan {
        experts: EXPERT,
        ..everything
    }
}

#[test]
fn small_prompts_and_tight_budgets_use_smaller_steps() {
    let (spec, _) = tiny();
    let available = smallest(&spec).total();
    let fit = planner::plan_prompt(&spec, 20, 16, 2, available).unwrap();
    assert_eq!(fit.workload.tokens_per_step, 4);
    assert_eq!(fit.experts, EXPERT);
    let short = planner::plan_prompt(&spec, 20, 3, 2, GIB).unwrap();
    assert_eq!(short.workload.tokens_per_step, 3);
    for (prompt, threads) in [(0, 2), (21, 2), (1, 0)] {
        assert!(planner::plan_prompt(&spec, 20, prompt, threads, GIB).is_err());
    }
    assert_eq!(
        planner::plan_prompt(&spec, 20, 16, 2, 1).unwrap_err().code,
        ErrorCode::DoesNotFit
    );
}

#[test]
fn a_cache_can_fit_without_covering_one_token() {
    let (spec, _) = tiny();
    let low = smallest(&spec);
    // Two routed layers with two active experts each.
    assert_eq!(low.expert_working_set, 4 * EXPERT);
    assert_eq!(low.cache_shortfall(), 3 * EXPERT);
    let exact = plan(&spec, &WORKLOAD, low.total() + 3 * EXPERT).unwrap();
    assert_eq!(exact.cache_shortfall(), 0);
    assert_eq!(plan(&spec, &WORKLOAD, GIB).unwrap().cache_shortfall(), 0);
}

#[test]
fn sizes_match_a_calculation_by_hand() {
    let (spec, all_tensors) = tiny();
    let plan = plan(&spec, &WORKLOAD, GIB).unwrap();
    // All tensors of this file are F32, so a tensor in memory is as large as in the file.
    assert_eq!(plan.weights, all_tensors - ALL_EXPERTS);
    // Two attention layers: keys and values of 2 heads x 4 numbers, for 20 tokens.
    let attention = 2 * 2 * (2 * 4) * 20 * 4;
    // Two short convolutions: 2 earlier tokens of 16 numbers, their checkpoint and their mark.
    let convolution = 2 * 3 * (2 * 16) * 4;
    assert_eq!(plan.history, attention + convolution);
    assert_eq!(plan.experts, ALL_EXPERTS, "never more than there is");
}

#[test]
fn one_byte_decides_whether_a_model_fits() {
    let (spec, _) = tiny();
    let smallest = smallest(&spec);
    assert_eq!(plan(&spec, &WORKLOAD, smallest.total()).unwrap(), smallest);

    let error = plan(&spec, &WORKLOAD, smallest.total() - 1).unwrap_err();
    assert_eq!(error.code, ErrorCode::DoesNotFit);
}

#[test]
fn spare_memory_goes_to_the_experts() {
    let (spec, _) = tiny();
    let smallest = smallest(&spec);
    let plan = plan(&spec, &WORKLOAD, smallest.total() + 1000).unwrap();
    assert_eq!(plan.experts, EXPERT + 1000);
    assert_eq!(plan.total(), smallest.total() + 1000);
}

#[test]
fn a_text_the_model_does_not_allow_is_refused() {
    let (spec, _) = tiny();
    for context in [0, 65, u64::MAX] {
        let workload = Workload {
            context,
            ..WORKLOAD
        };
        let error = plan(&spec, &workload, GIB).unwrap_err();
        assert_eq!(error.code, ErrorCode::InvalidRequest, "{context}");
    }
}

/// The example in document 07: 32 GiB, of which 20 GiB are free.
#[test]
fn the_reserve_stays_free() {
    let memory = Memory {
        total: 32 * GIB,
        free: 20 * GIB,
        used_by_engine: GIB,
    };
    let available = |reserve_percent, most| {
        memory.available(&Limits {
            reserve_percent,
            most,
        })
    };
    assert_eq!(available(Some(15), None).unwrap(), 16_320_875_725);
    assert_eq!(available(Some(0), None).unwrap(), 17 * GIB);
    assert!(
        Memory {
            free: 3 * GIB - 1,
            ..memory
        }
        .check_floor()
        .is_err()
    );
    assert!(
        Memory {
            free: 3 * GIB,
            ..memory
        }
        .check_floor()
        .is_ok()
    );
    // Without a choice, 15 percent or 3 GiB, whichever is more.
    assert_eq!(available(None, None), available(Some(15), None));
    let small = Memory {
        total: 16 * GIB,
        ..memory
    };
    let free = small.available(&Limits::default()).unwrap();
    assert_eq!(free, 13 * GIB);
    // A limit covers the whole program, so what it uses already counts.
    assert_eq!(available(Some(15), Some(12 * GIB)).unwrap(), 11 * GIB);
    assert_eq!(
        available(Some(15), Some(100 * GIB)).unwrap(),
        16_320_875_725
    );

    for (percent, most) in [(Some(63), None), (Some(15), Some(GIB))] {
        let error = available(percent, most).unwrap_err();
        assert_eq!(error.code, ErrorCode::DoesNotFit);
    }
    let error = available(Some(100), None).unwrap_err();
    assert_eq!(error.code, ErrorCode::InvalidRequest);
}

#[test]
fn this_computer_can_be_measured() {
    let memory = Memory::measure().unwrap();
    assert!(memory.free <= memory.total);
    assert!(memory.used_by_engine > 0 && memory.used_by_engine < memory.total);
}
