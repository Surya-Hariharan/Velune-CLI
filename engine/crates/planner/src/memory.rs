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
