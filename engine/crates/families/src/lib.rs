//! Turns a model file into a description of the model: its layers, sizes and tensors.
//!
//! Each family of models has its own file here. All of them produce the same [`ModelSpec`], so
//! the code that runs a model does not depend on the family.
//!
//! To add a family, write its `read` function and add its architecture name to [`read_model`].

mod binder;
mod lfm2moe;
mod llama_moe;
mod spec;

use artifacts::ModelFile;
use contracts::{EngineError, Result};

pub use spec::{
    AttentionSpec, DenseSpec, ExpertSpec, FeedForward, LayerSpec, Mixer, ModelSpec, RoutedSpec,
    ShortConvSpec,
};

/// Describes the model in `file`, or explains why this engine cannot run it.
pub fn read_model(file: &ModelFile) -> Result<ModelSpec> {
    match file.metadata.text("general.architecture")? {
        lfm2moe::ARCHITECTURE => lfm2moe::read(file),
        arch @ ("llama" | "qwen3moe") => llama_moe::read(file, arch),
        other => Err(EngineError::unsupported(format!(
            "this engine cannot run {other} models"
        ))),
    }
}
