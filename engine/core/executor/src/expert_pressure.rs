//! A worker process owns one execution domain. Its scheduler publishes a
//! relative CPU cost to the residency watchers of all participating devices.
//! No device I/O, file access or locks are needed in the residency loop.

use std::sync::atomic::{AtomicU8, Ordering};

static CPU_COST: AtomicU8 = AtomicU8::new(100);

/// Update the execution preference without altering the measured cost model.
pub fn set_cpu_cost(percent: u8) {
    let value = if (85..=150).contains(&percent) {
        percent
    } else {
        100
    };
    CPU_COST.store(value, Ordering::Relaxed);
}

pub(crate) fn cpu_cost() -> u8 {
    CPU_COST.load(Ordering::Relaxed)
}

/// Only CPU work for a priced, eligible miss is adjustable. Keep the
/// synchronization cost, transfer contention, hits and cache prices intact.
pub(crate) fn apply(
    words: &mut [(usize, i32)],
    priced: usize,
    cpu: usize,
    cpu_row: usize,
    percent: u8,
) {
    if percent == 100 || !words.contains(&(priced, 1)) {
        return;
    }
    for (index, value) in words {
        if (*index == cpu || *index == cpu_row) && *value > 0 {
            let scaled = (i64::from(*value) * i64::from(percent) + 99) / 100;
            *value = i32::try_from(scaled).unwrap_or(i32::MAX);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_eligible_misses_change() {
        let mut words = [(0, 1), (1, 110), (2, 20), (3, 5), (4, 100)];
        // One miss, a CPU handshake of 5 ns and a GPU link cost of 100 ns.
        assert!(words[1].1 + words[3].1 > words[4].1);
        apply(&mut words, 0, 1, 2, 85);
        assert_eq!(words, [(0, 1), (1, 94), (2, 17), (3, 5), (4, 100)]);
        assert!(words[1].1 + words[3].1 < words[4].1);
        for mut suppressed in [vec![(0, 0), (1, 110)], vec![(0, 1), (4, 100)]] {
            let before = suppressed.clone();
            apply(&mut suppressed, 0, 1, 2, 85);
            assert_eq!(suppressed, before);
        }
    }

    #[test]
    fn penalty_preserves_valid_words_and_invalid_feedback_resets() {
        set_cpu_cost(150);
        let mut words = [(0, 1), (1, i32::MAX), (2, 30), (3, 0)];
        apply(&mut words, 0, 1, 2, cpu_cost());
        assert_eq!(words, [(0, 1), (1, i32::MAX), (2, 45), (3, 0)]);
        set_cpu_cost(0);
        assert_eq!(cpu_cost(), 100);
    }
}
