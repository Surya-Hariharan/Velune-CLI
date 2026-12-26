//! Discrete device limits, independent of the host working set.
//! All sizes are bytes. Packed weights and device-wide telemetry are separate.
use contracts::{EngineError, Result};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DeviceReading {
    pub total: u64,
    pub free: u64,
}

impl DeviceReading {
    pub fn reserve(self) -> u64 {
        self.total / 100 * 15 + (self.total % 100 * 15).div_ceil(100)
    }

    pub fn check_reserve(self) -> Result<()> {
        if self.total == 0 || self.free < self.reserve() {
            return Err(EngineError::new(
                contracts::ErrorCode::DoesNotFit,
                "GPU free memory fell below the 15% reserve",
            ));
        }
        Ok(())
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
    /// The most bytes of weights for a caller that takes as many as fit and needs `allowance`
    /// bytes besides them. A weight cap cannot guarantee the reserve without telemetry.
    pub fn weight_limit(
        most: Option<u64>,
        allowance: u64,
        reading: Option<DeviceReading>,
    ) -> Result<u64> {
        let reading = reading.ok_or_else(|| {
            EngineError::unsupported("cannot verify the 15% GPU reserve without memory readings")
        })?;
        reading.check_reserve()?;
        let room = reading.room().saturating_sub(allowance);
        Ok(most.map_or(room, |limit| limit.min(room)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use contracts::ErrorCode;

    #[test]
    fn weights_take_the_room_that_is_left() {
        let mib = |n: u64| n << 20;
        let mut reading = DeviceReading {
            total: mib(8000),
            free: mib(7200),
        };
        // 1,200 MiB stay free and 500 are needed for other things.
        let limit = |most, reading| DevicePlan::weight_limit(most, mib(500), reading);
        assert_eq!(limit(None, Some(reading)).unwrap(), mib(5500));
        assert_eq!(limit(Some(mib(6000)), Some(reading)).unwrap(), mib(5500));
        assert_eq!(limit(Some(mib(4000)), Some(reading)).unwrap(), mib(4000));
        assert_eq!(
            limit(Some(mib(4000)), None).unwrap_err().code,
            ErrorCode::Unsupported
        );
        assert!(
            DeviceReading {
                total: 101,
                free: 15
            }
            .check_reserve()
            .is_err()
        );
        assert!(
            DeviceReading {
                total: 101,
                free: 16
            }
            .check_reserve()
            .is_ok()
        );
        assert_eq!(limit(None, None).unwrap_err().code, ErrorCode::Unsupported);
        reading.free = mib(1600);
        assert_eq!(limit(None, Some(reading)).unwrap(), 0);
    }
}
