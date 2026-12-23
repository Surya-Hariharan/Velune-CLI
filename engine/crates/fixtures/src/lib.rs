//! Writes small model files for tests. The engine itself never uses this crate.

mod gguf_writer;

pub use gguf_writer::{GgufWriter, Meta, save_bytes};
