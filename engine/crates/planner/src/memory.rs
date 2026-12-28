//! How much memory the engine may still take from this computer.

use contracts::{EngineError, ErrorCode, Result};
use sysinfo::{MemoryRefreshKind, ProcessRefreshKind, ProcessesToUpdate, System};

use crate::mib;

/// What the user allows.
#[derive(Debug, Clone, Copy, Default)]
pub struct Limits {
    /// RAM reserve percentage (default 15). The 3 GiB floor always applies.
    pub reserve_percent: Option<u64>,
    /// The most bytes the whole engine may use.
    pub most: Option<u64>,
}

impl Limits {
    /// Bytes that stay free on a computer with `total` bytes.
    fn reserve(&self, total: u64) -> Result<u64> {
        let part = |percent: u64| (u128::from(total) * u128::from(percent) / 100) as u64;
        match self.reserve_percent {
            Some(percent) if percent >= 100 => Err(EngineError::invalid_request(
                "memory reserve must be below 100 percent",
            )),
            Some(percent) => Ok(part(percent).max(3 << 30)),
            None => Ok(part(15).max(3 << 30)),
        }
    }
}

/// The computer's memory at one moment, in bytes.
#[derive(Debug, Clone, Copy)]
pub struct Memory {
    pub total: u64,
    pub free: u64,
    /// What this program uses already. `free` does not include it.
    pub used_by_engine: u64,
}

impl Memory {
    pub fn measure() -> Result<Self> {
        let unknown =
            |what| EngineError::new(ErrorCode::Unsupported, format!("cannot measure {what}"));
        let mut system = System::new();
        system.refresh_memory_specifics(MemoryRefreshKind::nothing().with_ram());
        let id = sysinfo::get_current_pid().map_err(|_| unknown("this program"))?;
        system.refresh_processes_specifics(
            ProcessesToUpdate::Some(&[id]),
            false,
            ProcessRefreshKind::nothing().with_memory(),
        );
        let engine = system.process(id).ok_or_else(|| unknown("this program"))?;
        if system.total_memory() == 0 {
            return Err(unknown("the memory of this computer"));
        }
        Ok(Self {
            total: system.total_memory(),
            free: system.available_memory(),
            used_by_engine: engine.memory(),
        })
    }

    /// Stop even when the expert store is empty or cannot shrink any further.
    pub fn check_floor(&self) -> Result<()> {
        if self.free < 3 << 30 {
            return Err(EngineError::new(
                ErrorCode::DoesNotFit,
                "less than 3 GiB of RAM free",
            ));
        }
        Ok(())
    }

    /// Conservative startup budget for a shared laptop. Leave an extra
    /// 512 MiB for transient allocations above the requested host reserve.
    /// The process ceiling includes the worker's current resident memory.
    pub fn laptop_limits(&self, limits: Limits) -> Result<Limits> {
        self.guarded_limits(limits, 2688 << 20)
    }

    /// Larger hosts can cache more experts, but only when memory is actually free.
    /// Allow a 3584 MiB process when the reserve plus 768 MiB of slack
    /// will remain free. Retain larger hosts' existing scaling above that.
    pub fn portable_limits(&self, limits: Limits) -> Result<Limits> {
        let extra =
            (self.total.saturating_sub(16 << 30) / 3).min(self.free.saturating_sub(8 << 30) / 2);
        let scaled = (2688 << 20) + extra;
        let room = self
            .free
            .min(self.total)
            .saturating_sub(limits.reserve(self.total)?);
        let cap = if room >= (4352 << 20) {
            scaled.max(3584 << 20)
        } else {
            scaled
        };
        self.guarded_limits(limits, cap.min(16 << 30))
    }

    fn guarded_limits(&self, mut limits: Limits, cap: u64) -> Result<Limits> {
        let reserve = limits.reserve(self.total)?;
        let room = self
            .free
            .min(self.total)
            .saturating_sub(reserve + (512 << 20));
        let ceiling = self.used_by_engine.saturating_add(room).min(cap);
        limits.most = Some(limits.most.unwrap_or(ceiling).min(ceiling));
        self.available(&limits)?;
        Ok(limits)
    }

    /// Negative when the resident process exceeds its cap or the system reserve is gone.
    pub fn headroom(&self, limits: &Limits) -> Result<i128> {
        let keep = limits.reserve(self.total)?;
        let host = i128::from(self.free.min(self.total)) - i128::from(keep);
        let process = i128::from(limits.most.unwrap_or(u64::MAX)) - i128::from(self.used_by_engine);
        Ok(host.min(process))
    }

    /// Bytes the engine may still allocate.
    pub fn available(&self, limits: &Limits) -> Result<u64> {
        let available = self.headroom(limits)?;
        if available <= 0 {
            return Err(EngineError::new(
                ErrorCode::DoesNotFit,
                format!(
                    "no memory may be used: {} MiB are free, {} MiB must stay free, \
                     the engine uses {} MiB",
                    mib(self.free),
                    mib(limits.reserve(self.total)?),
                    mib(self.used_by_engine)
                ),
            ));
        }
        Ok(available as u64)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn portable_cache_respects_available_memory_and_reserves() {
        let mut memory = Memory {
            total: 16 << 30,
            free: (7424 << 20) - 1,
            used_by_engine: 64 << 20,
        };
        let base = 2688 << 20;
        assert_eq!(
            memory.portable_limits(Limits::default()).unwrap().most,
            Some(base)
        );
        memory.free += 1;
        assert_eq!(
            memory.portable_limits(Limits::default()).unwrap().most,
            Some(3584 << 20)
        );
        assert_eq!(
            memory
                .portable_limits(Limits {
                    most: None,
                    reserve_percent: Some(20)
                })
                .unwrap()
                .most,
            Some(base)
        );
        assert_eq!(
            memory
                .portable_limits(Limits {
                    most: Some(3000 << 20),
                    ..Limits::default()
                })
                .unwrap()
                .most,
            Some(3000 << 20)
        );
        assert_eq!(
            memory.laptop_limits(Limits::default()).unwrap().most,
            Some(base)
        );
        memory.total = 32 << 30;
        memory.free = 12 << 30;
        assert_eq!(
            memory.portable_limits(Limits::default()).unwrap().most,
            Some(base + (2 << 30))
        );
        assert_eq!(
            memory
                .portable_limits(Limits {
                    most: Some(900 << 20),
                    reserve_percent: None
                })
                .unwrap()
                .most,
            Some(900 << 20)
        );
        memory.free = 8 << 30;
        assert_eq!(
            memory.portable_limits(Limits::default()).unwrap().most,
            Some(base)
        );
    }

    #[test]
    fn laptop_budget_keeps_the_tighter_ceiling() {
        let mut memory = Memory {
            total: 16 << 30,
            free: 7 << 30,
            used_by_engine: 64 << 20,
        };
        let limits = Limits::default();
        assert_eq!(memory.laptop_limits(limits).unwrap().most, Some(2688 << 20));
        let small = Limits {
            most: Some(900 << 20),
            ..limits
        };
        assert_eq!(memory.laptop_limits(small).unwrap().most, small.most);
        memory.free = 4 << 30;
        assert_eq!(memory.laptop_limits(limits).unwrap().most, Some(576 << 20));
        assert_eq!(memory.portable_limits(small).unwrap().most, Some(576 << 20));
        let strict = Limits {
            reserve_percent: Some(25),
            ..limits
        };
        assert_eq!(
            memory.laptop_limits(strict).unwrap_err().code,
            ErrorCode::DoesNotFit
        );
        memory.free = 3500 << 20;
        assert!(memory.laptop_limits(limits).is_err());
    }
}
