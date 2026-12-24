//! The arithmetic of the engine. It knows numbers and matrices, not models or files.

/// Cumulative for a device lifetime. Timers measure host wall time.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct GpuStats {
    pub submissions: u64,
    pub upload_flushes: u64,
    pub pending_weight_bytes: u64,
    pub peak_pending_weight_bytes: u64,
    pub buffer_creations: u64,
    pub weight_upload_bytes: u64,
    pub activation_upload_bytes: u64,
    pub readback_bytes: u64,
    pub wait: std::time::Duration,
    pub submit: std::time::Duration,
    pub weight_upload: std::time::Duration,
    /// Part of `wait` in which the graph's shaders ran, by the device's own clock.
    pub shaders: std::time::Duration,
}

mod decode;
#[cfg(feature = "gpu")]
pub mod gpu;
mod math;
mod matrix;

pub use decode::{Decoder, decoder};
pub use math::{Rotation, all_finite, dot, rms_norm, sigmoid, silu, softmax, top_k};
pub use matrix::Matrix;
