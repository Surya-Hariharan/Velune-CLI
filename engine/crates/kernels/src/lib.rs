//! The arithmetic of the engine. It knows numbers and matrices, not models or files.

mod decode;
#[cfg(feature = "gpu")]
pub mod gpu;
mod math;
mod matrix;

pub use decode::{Decoder, decoder};
pub use math::{Rotation, all_finite, dot, rms_norm, sigmoid, silu, softmax, top_k};
pub use matrix::Matrix;
