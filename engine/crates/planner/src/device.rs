//! Discrete device limits, independent of the host working set.
//! All sizes are bytes. Packed weights and device-wide telemetry are separate.
use contracts::{EngineError, ErrorCode, Result};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DeviceReading {
    pub total: u64,
    pub free: u64,
}

impl DeviceReading {
    pub fn reserve(self) -> u64 {
        self.total / 100 * 15 + (self.total % 100 * 15).div_ceil(100)
    }

    pub fn room(self) -> u64 {
        self.free.min(self.total).saturating_sub(self.reserve())
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct DevicePlan {
    pub weights: u64,
    pub allowance: u64,
    pub initial: Option<DeviceReading>,
}

impl DevicePlan {
    pub fn new(weights: u64, initial: Option<DeviceReading>) -> Result<Self> {
        // Hardware/driver overhead varied with weight volume in local trials.
        // This is an admission estimate. Live readings still govern growth.
        Self::with_allowance(weights, (512 << 20).max(weights.div_ceil(3)), initial)
    }

    /// For a caller that knows how much device memory it needs besides the weights.
    pub fn with_allowance(
        weights: u64,
        allowance: u64,
        initial: Option<DeviceReading>,
    ) -> Result<Self> {
        if let Some(reading) = initial
            && weights
                .checked_add(allowance)
                .is_none_or(|n| n > reading.room())
        {
            return Err(EngineError::new(
                ErrorCode::DoesNotFit,
                format!(
                    "GPU needs {} MiB of weights plus {} MiB estimated overhead, {} MiB available after reserve",
                    weights.div_ceil(1 << 20),
                    allowance.div_ceil(1 << 20),
                    reading.room() >> 20
                ),
            ));
        }
        Ok(Self {
            weights,
            allowance,
            initial,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn admission_includes_reserve_and_volume_dependent_overhead() {
        let weights = 4096_u64 << 20;
        let needed = weights + weights.div_ceil(3);
        let mut r = DeviceReading {
            total: 8192 << 20,
            free: 0,
        };
        r.free = r.reserve() + needed;
        assert!(DevicePlan::new(weights, Some(r)).is_ok());
        r.free -= 1;
        assert_eq!(
            DevicePlan::new(weights, Some(r)).unwrap_err().code,
            ErrorCode::DoesNotFit
        );
        assert!(DevicePlan::new(u64::MAX, Some(r)).is_err());
        assert_eq!(
            DevicePlan::new(256 << 20, None).unwrap().allowance,
            512 << 20
        );
    }
}
