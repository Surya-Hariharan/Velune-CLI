//! The arithmetic of the engine. It knows numbers and matrices, not models or files.

/// Time spent on the graphics card since it was opened, by the program's clock.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct GpuStats {
    pub wait: std::time::Duration,
    pub submit: std::time::Duration,
    pub weight_upload: std::time::Duration,
    pub submissions: u64,
    pub readbacks: u64,
    pub download_time: std::time::Duration,
    pub download_bytes: u64,
    pub write_bytes: u64,
    pub write_time: std::time::Duration,
    pub copy_time: std::time::Duration,
    pub detailed: bool,
    pub matrix: std::time::Duration,
    pub attention: std::time::Duration,
    pub routing: std::time::Duration,
    pub other: std::time::Duration,
    /// Device clock intervals. Queued work may overlap the host.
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
