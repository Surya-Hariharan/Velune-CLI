//! Shared load checks for CPU streaming and guarded GPU execution.
use crate::Sequence;
use contracts::{EngineError, ErrorCode, Result};
use std::time::{Duration, Instant};
use sysinfo::{MINIMUM_CPU_UPDATE_INTERVAL, MemoryRefreshKind, System};
fn stop(reason: &str) -> EngineError {
    EngineError::new(ErrorCode::ExecutionFailed, reason)
}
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

pub(crate) struct HostGuard {
    system: System,
    sampled: Instant,
    busy: bool,
    checked: Option<Instant>,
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

impl HostGuard {
    pub fn new() -> Result<Self> {
        let mut system = System::new();
        system.refresh_cpu_usage();
        if system.cpus().is_empty() {
            return Err(stop("CPU counters unavailable"));
        }
        let sampled = Instant::now();
        std::thread::sleep(MINIMUM_CPU_UPDATE_INTERVAL.max(LOAD_INTERVAL));
        Ok(Self {
            system,
            sampled,
            busy: false,
            checked: None,
        })
    }

    pub fn check(
        &mut self,
        free_gpu: u64,
        utilization: impl FnOnce() -> Option<u32>,
    ) -> Result<bool> {
        self.system
            .refresh_memory_specifics(MemoryRefreshKind::nothing().with_ram());
        check_margin(self.system.available_memory(), free_gpu)?;
        if self.sampled.elapsed() >= MINIMUM_CPU_UPDATE_INTERVAL.max(LOAD_INTERVAL) {
            self.system.refresh_cpu_usage();
            self.busy = pressure(self.busy, self.system.global_cpu_usage(), utilization())?;
            self.sampled = Instant::now();
        }
        Ok(self.busy)
    }

    // No GPU is used on this path. Only the CPU and RAM counters apply.
    pub fn cpu(&mut self, sequence: Option<&Sequence>) -> Result<()> {
        if self
            .checked
            .is_some_and(|at| at.elapsed() < Duration::from_millis(25))
        {
            return Ok(());
        }
        self.checked = None;
        let start = Instant::now();
        while self.check(u64::MAX, || Some(0))? {
            if let Some(s) = sequence {
                s.check_stop()?;
            }
            if start.elapsed() >= Duration::from_secs(5) {
                return Err(stop("CPU load remained high for five seconds"));
            }
            std::thread::sleep(Duration::from_millis(25));
        }
        self.checked = Some(Instant::now());
        Ok(())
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
}
