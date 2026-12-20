//! Ranking: an explicit phase, run at actual recorded invocations, that
//! measures optional members and publishes measured regions. Trials never
//! compare outcomes and never admit anything.

use crate::executable::ExecutableVariant;
use seismic_lang::expr::compiled::InvocationValues;
use seismic_native_target::TargetFamily;
use std::sync::Arc;
use std::time::Duration;

#[derive(Clone, Debug)]
pub struct RankingOptions {
    /// Wall time for all optional work of one kernel.
    pub time: Duration,
    /// Recorded buckets measured.
    pub points: u32,
    /// Seed of synthetic content and proposals.
    pub seed: u64,
}

impl Default for RankingOptions {
    fn default() -> Self {
        Self {
            time: Duration::from_secs(10),
            points: 12,
            seed: 0,
        }
    }
}

#[derive(Clone, Copy, Debug)]
pub struct TrialProtocol {
    pub warmup: u32,
    pub trials: u32,
}

impl TrialProtocol {
    pub const SCREEN: Self = Self {
        warmup: 1,
        trials: 3,
    };
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defaults_bound_exploration_only() {
        let options = RankingOptions::default();
        assert_eq!(options.time, Duration::from_secs(10));
        assert_eq!(options.points, 12);
        assert_eq!(options.seed, 0);
        assert_eq!(TrialProtocol::SCREEN.warmup, 1);
        assert_eq!(TrialProtocol::SCREEN.trials, 3);
    }
}
