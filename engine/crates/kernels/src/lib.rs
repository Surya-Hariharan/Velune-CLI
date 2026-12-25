//! The arithmetic of the engine. It knows numbers and matrices, not models or files.

/// Time spent on the graphics card since it was opened, by the program's clock.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct GpuStats {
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
mod packed;

pub use decode::{Decoder, decoder};
pub use math::{Rotation, all_finite, dot, rms_norm, sigmoid, silu, softmax, top_k};
pub use matrix::Matrix;
