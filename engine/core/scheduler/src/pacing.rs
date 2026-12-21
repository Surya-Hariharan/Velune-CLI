//! A managed worker reads its private duty setting at round boundaries.
//! The launcher samples device-wide activity. The scheduler measures accepted
//! output per unit of round service time, including CPU and transfer time.

use std::io::Read;
use std::path::PathBuf;
use std::time::Duration;

const POLL_NS: u64 = 250_000_000;
const MAX_WAIT_NS: u64 = 100_000_000;

#[derive(Default)]
struct Sample {
    tokens: usize,
    rounds: u32,
    nanos: u64,
}

impl Sample {
    fn observe(&mut self, tokens: usize, elapsed: u64) -> Option<f64> {
        self.tokens = self.tokens.saturating_add(tokens);
        self.rounds = self.rounds.saturating_add(1);
        self.nanos = self.nanos.saturating_add(elapsed);
        if self.tokens < 8 || self.rounds < 4 || self.nanos == 0 {
            return None;
        }
        let rate = self.tokens as f64 / self.nanos as f64;
        *self = Self::default();
        Some(rate)
    }
}

#[derive(Default)]
struct DecodeTrial {
    previous: Option<(u64, usize)>,
    neutral: Option<f64>,
    sample: Sample,
    testing: bool,
    slow: u8,
}

impl DecodeTrial {
    fn cost(&self, requested: u8) -> u8 {
        if requested < 100 && (self.neutral.is_none() || self.slow >= 2) {
            return 100;
        }
        requested
    }

    // Compare adjacent single-request decode windows. Exclude the first round,
    // whose accepted-token delta is unknown, and never mix placement modes.
    fn observe(&mut self, current: Option<(u64, usize)>, elapsed: u64, cost: u8) -> bool {
        let delta = current
            .zip(self.previous)
            .and_then(|((id, total), (last, before))| {
                if id == last {
                    total.checked_sub(before)
                } else {
                    None
                }
            });
        let Some(tokens) = delta else {
            *self = Self {
                previous: current,
                ..Self::default()
            };
            return false;
        };
        self.previous = current;
        if self.slow >= 2 {
            return false;
        }
        if cost > 100 || self.testing != (cost < 100) {
            self.testing = cost < 100;
            self.sample = Sample::default();
            self.slow = 0;
        }
        if cost > 100 {
            self.neutral = None;
            return false;
        }
        let Some(rate) = self.sample.observe(tokens, elapsed) else {
            return false;
        };
        if cost == 100 {
            self.neutral = Some(rate);
        } else if self.neutral.is_some_and(|base| rate < base * 0.85) {
            self.slow += 1;
        } else {
            self.slow = 0;
        }
        self.slow == 2
    }
}

pub(crate) struct Pacing {
    path: PathBuf,
    duty: u8,
    refresh_at: u64,
    ready_at: u64,
    cpu_cost: u8,
    trial: Option<DecodeTrial>,
}

impl Pacing {
    pub(crate) fn managed() -> Option<Self> {
        std::env::var_os("VELUNE_ROUND_DUTY_FILE").map(|path| Self {
            path: path.into(),
            duty: 100,
            refresh_at: 0,
            ready_at: 0,
            cpu_cost: 100,
            trial: None,
        })
    }

    pub(crate) fn refresh(&mut self, now: u64) {
        if now < self.refresh_at {
            return;
        }
        self.refresh_at = now.saturating_add(POLL_NS);
        // A transient read error keeps the duty and clears the CPU bias. The launcher owns
        // the independent pressure cutoff and the lifetime of the file.
        let mut bytes = [0, 100];
        self.cpu_cost = 100;
        if let Ok(len @ (1 | 2)) =
            std::fs::File::open(&self.path).and_then(|mut file| file.read(&mut bytes))
        {
            if !(1..=100).contains(&bytes[0]) {
                self.trial = None;
                return;
            }
            self.duty = bytes[0];
            if len == 2 && (85..=150).contains(&bytes[1]) {
                self.trial.get_or_insert_with(DecodeTrial::default);
                self.cpu_cost = bytes[1];
            } else {
                self.trial = None;
            }
        } else {
            self.trial = None;
        }
    }

    pub(crate) fn cpu_cost(&self) -> u8 {
        self.trial
            .as_ref()
            .map_or(self.cpu_cost, |trial| trial.cost(self.cpu_cost))
    }

    pub(crate) fn observe_decode(&mut self, current: Option<(u64, usize)>, elapsed: u64) -> bool {
        let cost = self.cpu_cost();
        self.trial
            .as_mut()
            .is_some_and(|trial| trial.observe(current, elapsed, cost))
    }

    pub(crate) fn completed(&mut self, now: u64, elapsed: u64) {
        let duty = u64::from(self.duty);
        let pause = elapsed.saturating_mul(100 - duty) / duty;
        self.ready_at = now.saturating_add(pause.min(MAX_WAIT_NS));
    }

    pub(crate) fn remaining(&self, now: u64) -> Option<Duration> {
        (self.ready_at > now).then(|| Duration::from_nanos(self.ready_at - now))
    }

    pub(crate) fn prefill(&self, rows: usize) -> usize {
        // Never enlarge a memory-constrained grant or shrink a small one.
        let divisor = match self.duty {
            1..=40 => 4,
            41..=75 => 2,
            _ => 1,
        };
        rows.min((rows / divisor).max(32))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pacing(duty: u8) -> Pacing {
        Pacing {
            path: PathBuf::new(),
            duty,
            ready_at: 0,
            cpu_cost: 100,
            trial: None,
            refresh_at: 0,
        }
    }

    #[test]
    fn slow_decode_withdraws_preference_without_changing_duty_or_host_protection() {
        let mut p = pacing(40);
        p.trial = Some(DecodeTrial::default());
        p.cpu_cost = 85;
        for i in 0..=8 {
            assert_eq!(p.cpu_cost(), 100);
            assert!(!p.observe_decode(Some((1, i)), 100));
        }
        for i in 9..=24 {
            assert_eq!(p.cpu_cost(), 85);
            assert_eq!(p.observe_decode(Some((1, i)), 125), i == 24);
        }
        assert_eq!(p.cpu_cost(), 100);
        assert_eq!(p.duty, 40);
        p.cpu_cost = 150;
        assert_eq!(p.cpu_cost(), 150);
        p.cpu_cost = 90;
        for i in 0..=8 {
            assert!(!p.observe_decode(Some((2, i)), 100));
        }
        assert_eq!(p.cpu_cost(), 90);
        assert!(!p.observe_decode(None, 1));
        assert_eq!(p.cpu_cost(), 100);
    }

    #[test]
    fn accepted_tokens_and_consecutive_windows_determine_rollback() {
        let mut p = pacing(50);
        p.trial = Some(DecodeTrial::default());
        p.cpu_cost = 95;
        for i in 0..=8 {
            p.observe_decode(Some((7, i)), 100);
        }
        let mut total = 8;
        for elapsed in [300, 200, 300] {
            for _ in 0..4 {
                total += 2;
                assert!(!p.observe_decode(Some((7, total)), elapsed));
            }
            assert_eq!(p.cpu_cost(), 95);
        }
        assert!(!p.observe_decode(Some((7, 0)), 100));
        assert_eq!(p.cpu_cost(), 100);
    }

    #[test]
    fn host_pressure_requires_a_new_neutral_baseline() {
        let mut p = pacing(40);
        p.trial = Some(DecodeTrial::default());
        p.cpu_cost = 85;
        for i in 0..=8 {
            p.observe_decode(Some((1, i)), 100);
        }
        assert_eq!(p.cpu_cost(), 85);
        p.cpu_cost = 150;
        p.observe_decode(Some((1, 9)), 200);
        p.cpu_cost = 85;
        assert_eq!(p.cpu_cost(), 100);
        for i in 10..=17 {
            p.observe_decode(Some((1, i)), 100);
        }
        assert_eq!(p.cpu_cost(), 85);
    }

    #[test]
    fn early_wakes_do_not_restart_the_delay() {
        let mut p = pacing(40);
        p.completed(10_000_000, 10_000_000);
        assert_eq!(p.remaining(10_000_000), Some(Duration::from_millis(15)));
        assert_eq!(p.remaining(24_000_000), Some(Duration::from_millis(1)));
        assert_eq!(p.remaining(25_000_000), None);
    }

    #[test]
    fn bounds_and_full_speed() {
        let mut p = pacing(1);
        p.completed(0, u64::MAX);
        assert_eq!(p.remaining(0), Some(Duration::from_millis(100)));
        p.duty = 100;
        p.completed(50, 50);
        assert_eq!(p.remaining(50), None);
        assert_eq!(p.prefill(512), 512);
    }

    #[test]
    fn smaller_prefill_never_overrides_memory_pressure() {
        assert_eq!(pacing(40).prefill(512), 128);
        assert_eq!(pacing(60).prefill(512), 256);
        assert_eq!(pacing(20).prefill(8), 8);
        assert_eq!(pacing(20).prefill(0), 0);
    }

    #[test]
    fn accepts_valid_feedback_and_keeps_last_setting_on_read_error() {
        let path = std::env::temp_dir().join(format!("velune-duty-{}", std::process::id()));
        let mut p = pacing(100);
        p.path = path.clone();
        let mut file = std::fs::File::create_new(&path).unwrap();
        std::io::Write::write_all(&mut file, &[40]).unwrap();
        drop(file);
        p.refresh(0);
        assert_eq!(p.duty, 40);
        std::fs::write(&path, [80, 85]).unwrap();
        p.refresh(POLL_NS - 1);
        assert_eq!(p.duty, 40);
        p.refresh(POLL_NS);
        assert_eq!(p.duty, 80);
        assert_eq!(p.cpu_cost(), 100);
        assert!(p.trial.is_some());
        std::fs::write(&path, [0]).unwrap();
        p.refresh(2 * POLL_NS);
        assert_eq!(p.duty, 80);
        assert_eq!(p.cpu_cost(), 100);
        std::fs::remove_file(path).unwrap();
        p.refresh(3 * POLL_NS);
        assert_eq!(p.duty, 80);
    }
}
