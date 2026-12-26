//! Optional GPU temperature checks at work boundaries. No changes to the math.
use std::cell::{Cell, RefCell};
use std::time::{Duration, Instant};
use sysinfo::{MINIMUM_CPU_UPDATE_INTERVAL, MemoryRefreshKind, System};

use contracts::{EngineError, ErrorCode, Result};
use kernels::gpu::resident::Compute;
use planner::Memory;

use crate::sequence::Sequence;

const INTERVAL: Duration = Duration::from_millis(25);
const STABLE: Duration = Duration::from_millis(500);
const TIMEOUT: Duration = Duration::from_secs(5);

// A utilization sample covers a time window. Never count the same reading
// as several independent samples while waiting for the counters to refresh.
const LOAD_INTERVAL: Duration = Duration::from_millis(200);

fn check_margin(ram: u64, vram: u64) -> Result<()> {
    if ram < 3200 << 20 || vram < 1250 << 20 {
        return Err(EngineError::new(
            ErrorCode::DoesNotFit,
            "laptop memory margin exhausted",
        ));
    }
    Ok(())
}

struct Laptop {
    system: System,
    sampled: Instant,
    busy: bool,
}

fn pressure(busy: bool, cpu: f32, gpu: Option<u32>) -> Result<bool> {
    if !(0.0..=100.0).contains(&cpu) {
        return Err(stop("invalid CPU utilization"));
    }
    let gpu = gpu
        .filter(|u| *u <= 100)
        .ok_or_else(|| stop("GPU utilization unavailable"))?;
    Ok(if busy {
        cpu > 70.0 || gpu > 70
    } else {
        cpu >= 85.0 || gpu >= 85
    })
}

impl Laptop {
    fn check(&mut self, gpu: &Compute) -> Result<bool> {
        let reading = super::device_reading(gpu)?;
        self.system
            .refresh_memory_specifics(MemoryRefreshKind::nothing().with_ram());
        check_margin(self.system.available_memory(), reading.free)?;
        if self.sampled.elapsed() >= MINIMUM_CPU_UPDATE_INTERVAL.max(LOAD_INTERVAL) {
            self.system.refresh_cpu_usage();
            self.busy = pressure(self.busy, self.system.global_cpu_usage(), gpu.utilization())?;
            self.sampled = Instant::now();
        }
        Ok(self.busy)
    }
}

#[derive(Default)]
struct Cooling {
    laptop: bool,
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
        let (pause, resume, cutoff) = if self.laptop {
            (67, 63, 73)
        } else {
            (70, 65, 75)
        };
        if t >= cutoff {
            return Err(stop(&format!("GPU reached the {cutoff} C cutoff")));
        }
        if t >= pause {
            self.since.get_or_insert(now);
        }
        let Some(start) = self.since else {
            return Ok(false);
        };
        if now - start >= TIMEOUT {
            return Err(stop("GPU cooling exceeded five seconds"));
        }
        if t > resume {
            self.cool = None;
        } else if now - *self.cool.get_or_insert(now) >= STABLE {
            self.since = None;
            self.cool = None;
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
    laptop: Option<RefCell<Laptop>>,
    pub load_holds: Cell<u64>,
    pub load_paused: Cell<Duration>,
    last: Cell<Option<(Instant, Duration)>>,
    debt: Cell<Duration>,
    pub paced: Cell<Duration>,
    sampled: Cell<Option<Instant>>,
    pub peak: Cell<u32>,
    pub holds: Cell<u64>,
    pub paused: Cell<Duration>,
}

impl Guard {
    pub fn laptop() -> Result<Self> {
        let mut system = System::new();
        system.refresh_cpu_usage();
        if system.cpus().is_empty() {
            return Err(stop("CPU counters unavailable"));
        }
        let sampled = Instant::now();
        // CPU usage is a delta. Require a full measurement window before work.
        std::thread::sleep(MINIMUM_CPU_UPDATE_INTERVAL.max(LOAD_INTERVAL));
        Ok(Self {
            laptop: Some(RefCell::new(Laptop {
                system,
                sampled,
                busy: false,
            })),
            ..Self::default()
        })
    }

    pub fn is_laptop(&self) -> bool {
        self.laptop.is_some()
    }

    pub fn poll(&self, gpu: &Compute) -> Result<()> {
        if self.sampled.get().is_some_and(|t| t.elapsed() < INTERVAL) {
            return Ok(());
        }
        self.check(gpu, None)
    }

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
        let mut state = Cooling {
            laptop: self.is_laptop(),
            ..Default::default()
        };
        let mut busy_since = None;
        let mut hot_since = None;
        loop {
            if let Some(sequence) = sequence {
                sequence.check_stop()?;
            }
            let temperature = gpu.temperature();
            self.peak.set(self.peak.get().max(temperature.unwrap_or(0)));
            let hot = state.wait(start.elapsed(), temperature)?;
            let busy = match &self.laptop {
                Some(laptop) => laptop.borrow_mut().check(gpu)?,
                None => false,
            };
            if busy {
                if busy_since.is_none() {
                    self.load_holds.set(self.load_holds.get() + 1);
                    busy_since = Some(Instant::now());
                }
            } else if let Some(since) = busy_since.take() {
                self.load_paused
                    .set(self.load_paused.get() + since.elapsed());
            }
            if !hot {
                if let Some(since) = hot_since.take() {
                    self.paused
                        .set(self.paused.get() + Instant::now().duration_since(since));
                }
                if !busy {
                    self.sampled.set(Some(Instant::now()));
                    return Ok(());
                }
            } else if hot_since.is_none() {
                self.holds.set(self.holds.get() + 1);
                hot_since = Some(Instant::now());
            }
            if start.elapsed() >= TIMEOUT {
                return Err(stop("resource hold exceeded five seconds"));
            }
            if !self.is_laptop() {
                super::device_reading(gpu)?;
                Memory::measure()?.check_floor()?;
            }
            std::thread::sleep(INTERVAL);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn either_memory_margin_can_stop_the_worker() {
        let ram = 3200 << 20;
        let vram = 1250 << 20;
        assert!(check_margin(ram, vram).is_ok());
        assert!(check_margin(ram - 1, vram).is_err());
        assert!(check_margin(ram, vram - 1).is_err());
    }

    #[test]
    fn load_hold_needs_both_counters_to_recover() {
        assert!(pressure(false, 85., Some(0)).unwrap());
        assert!(pressure(false, 0., Some(85)).unwrap());
        assert!(pressure(true, 71., Some(70)).unwrap());
        assert!(pressure(true, 70., Some(71)).unwrap());
        assert!(!pressure(true, 70., Some(70)).unwrap());
        assert!(pressure(false, f32::NAN, Some(0)).is_err());
        assert!(pressure(true, 0., None).is_err());
        assert!(pressure(false, 0., Some(101)).is_err());
    }

    #[test]
    fn laptop_stays_conservative_after_recovery() {
        let mut state = Cooling {
            laptop: true,
            ..Default::default()
        };
        assert!(state.wait(Duration::ZERO, Some(67)).unwrap());
        assert!(state.wait(INTERVAL, Some(63)).unwrap());
        assert!(!state.wait(STABLE + INTERVAL, Some(63)).unwrap());
        assert!(state.wait(STABLE + INTERVAL, Some(67)).unwrap());
        assert!(state.wait(STABLE + INTERVAL, Some(73)).is_err());
    }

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
