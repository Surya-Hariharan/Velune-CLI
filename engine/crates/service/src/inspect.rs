//! `velune-engine inspect <file>`: what a model file contains. It reads the header only.

use std::collections::BTreeMap;
use std::path::Path;

use artifacts::{ModelFile, Tensor};
use contracts::Result;
use serde_json::json;

pub fn inspect(path: &Path) -> Result<String> {
    let model = ModelFile::open(path)?;
    let architecture = model.metadata.text("general.architecture")?;
    let experts = model
        .metadata
        .u64(&format!("{architecture}.expert_count"))
        .unwrap_or(0);

    let mut encodings: BTreeMap<&str, (usize, u64)> = BTreeMap::new();
    for Tensor {
        encoding, bytes, ..
    } in model.tensors()
    {
        let (count, total) = encodings.entry(encoding.name).or_default();
        *count += 1;
        *total += bytes;
    }
    let encodings: BTreeMap<_, _> = encodings
        .into_iter()
        .map(|(name, (tensors, bytes))| (name, json!({"tensors": tensors, "bytes": bytes})))
        .collect();

    let summary = json!({
        "architecture": architecture,
        "experts": experts,
        "file_bytes": model.blob.len(),
        "metadata": model.metadata.len(),
        "tensors": model.tensors().len(),
        "encodings": encodings,
        "family": match families::read_model(&model) {
            Ok(_) => "known".to_owned(),
            Err(error) => error.to_string(),
        },
    });
    Ok(format!("{summary:#}"))
}
