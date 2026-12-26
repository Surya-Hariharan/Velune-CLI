//! Optional GPU temperature checks at work boundaries. No changes to the math.
use std::cell::Cell;
use std::time::{Duration, Instant};

use contracts::{EngineError, ErrorCode, Result};
use kernels::gpu::resident::Compute;
use planner::Memory;

use crate::sequence::Sequence;

const INTERVAL: Duration = Duration::from_millis(25);
const STABLE: Duration = Duration::from_millis(500);
const TIMEOUT: Duration = Duration::from_secs(5);

#[derive(Default)]
struct Cooling {
    since: Option<Duration>,
    cool: Option<Duration>,
}

fn stop(reason: &str) -> EngineError {
    EngineError::new(ErrorCode::ExecutionFailed, reason)
}

impl Cooling {
    fn wait(&mut self, now: Duration, temperature: Option<u32>) -> Result<bool> {
        let t = temperature
            .filter(|t| *t > 0)
            .ok_or_else(|| stop("GPU temperature unavailable"))?;
        if t >= 75 {
            return Err(stop("GPU reached the 75 C cutoff"));
        }
        if t >= 70 {
            self.since.get_or_insert(now);
        }
        let Some(start) = self.since else {
            return Ok(false);
        };
        if now - start >= TIMEOUT {
            return Err(stop("GPU cooling exceeded five seconds"));
        }
        if t > 65 {
            self.cool = None;
        } else if now - *self.cool.get_or_insert(now) >= STABLE {
            *self = Self::default();
            return Ok(false);
        }
        Ok(true)
    }
}

// Time waiting for GPU results and uploading weights approximates active work.
// Count drive stalls and prior sleeps towards the interval. Never bank idle time.
fn delay(debt: Duration, work: Duration, elapsed: Duration) -> Duration {
    (debt + work * 5 / 3).saturating_sub(elapsed)
}

#[derive(Default)]
pub(super) struct Guard {
    last: Cell<Option<(Instant, Duration)>>,
    debt: Cell<Duration>,
    pub paced: Cell<Duration>,
    sampled: Cell<Option<Instant>>,
    pub peak: Cell<u32>,
    pub holds: Cell<u64>,
    pub paused: Cell<Duration>,
}

impl Guard {
    pub fn pace(&self, gpu: &Compute, upload: Duration, sequence: &Sequence) -> Result<()> {
        let now = Instant::now();
        let total = gpu.times().wait + upload;
        if let Some((before, previous)) = self.last.replace(Some((now, total))) {
            let debt = delay(self.debt.get(), total - previous, now - before);
            self.debt.set(debt.min(INTERVAL));
            if debt >= Duration::from_millis(8) {
                sequence.check_stop()?;
                std::thread::sleep(debt.min(INTERVAL));
                self.paced.set(self.paced.get() + now.elapsed());
                sequence.check_stop()?;
            }
        }
        self.check(gpu, Some(sequence))
    }

    pub fn check(&self, gpu: &Compute, sequence: Option<&Sequence>) -> Result<()> {
        if sequence.is_some() && self.sampled.get().is_some_and(|t| t.elapsed() < INTERVAL) {
            return Ok(());
        }
        // Never mark a cancelled or failed cooling interval as a successful check.
        self.sampled.set(None);
        let start = Instant::now();
        let mut state = Cooling::default();
        let mut held = false;
        loop {
            if let Some(sequence) = sequence {
                sequence.check_stop()?;
            }
            let temperature = gpu.temperature();
            self.peak.set(self.peak.get().max(temperature.unwrap_or(0)));
            if !state.wait(start.elapsed(), temperature)? {
                if held {
                    self.paused.set(self.paused.get() + start.elapsed());
                }
                self.sampled.set(Some(Instant::now()));
                return Ok(());
            }
            if !held {
                self.holds.set(self.holds.get() + 1);
                held = true;
            }
            super::device_reading(gpu)?;
            Memory::measure()?.check_floor()?;
            std::thread::sleep(INTERVAL);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn drive_waits_and_sleep_pay_for_gpu_work() {
        let ms = Duration::from_millis;
        assert_eq!(delay(ms(0), ms(15), ms(15)), ms(10));
        assert_eq!(delay(ms(10), ms(0), ms(10)), ms(0));
        assert_eq!(delay(ms(0), ms(15), ms(90)), ms(0));
    }

    #[test]
    fn brief_cooling_does_not_release_the_hold() {
        let mut state = Cooling::default();
        let mut wait = |ms, t| state.wait(Duration::from_millis(ms), Some(t)).unwrap();
        assert!(!wait(0, 69));
        assert!(wait(10, 70));
        assert!(wait(20, 65));
        assert!(wait(500, 66));
        assert!(wait(530, 65));
        assert!(wait(1029, 64));
        assert!(!wait(1030, 65));
        assert!(!wait(1040, 69));
    }

    #[test]
    fn cutoff_missing_sensor_and_timeout_stop_work() {
        for value in [None, Some(0), Some(75), Some(80)] {
            assert!(Cooling::default().wait(Duration::ZERO, value).is_err());
        }
        let mut state = Cooling::default();
        assert!(state.wait(Duration::ZERO, Some(74)).unwrap());
        assert!(state.wait(TIMEOUT, Some(68)).is_err());
    }
}
