//! Decides how much memory each part of the engine may use, before any weight is read.
//!
//! `memory.rs` finds out how much the engine may take from this computer. `plan.rs` divides it.

mod device;
mod memory;
pub use device::{DevicePlan, DeviceReading};
mod plan;

pub use memory::{Limits, Memory};
pub use plan::{Plan, Workload, plan, plan_prompt};

/// Bytes as whole MiB, for messages.
fn mib(bytes: u64) -> u64 {
    bytes >> 20
}
