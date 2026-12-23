//! Writes small model files for tests. The engine itself never uses this crate.

mod gguf_writer;

pub use gguf_writer::{GgufWriter, Meta, save_bytes};

/// A complete tiny model. `tools/tiny_model.py` writes it together with its expected results.
pub fn tiny_model() -> std::path::PathBuf {
    std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("data/tiny.gguf")
}

/// The result of every stage of the tiny model for one prompt, as JSON.
pub const TINY_EXPECTED: &str = include_str!("../data/tiny.expected.json");
