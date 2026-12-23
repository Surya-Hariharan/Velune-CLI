//! Finds tensors by name, checks their shapes, and notices what a family forgot.

use std::collections::HashSet;

use artifacts::{ModelFile, Tensor};
use contracts::{EngineError, Result};

pub struct Binder<'a> {
    file: &'a ModelFile,
    used: HashSet<String>,
}

impl<'a> Binder<'a> {
    pub fn new(file: &'a ModelFile) -> Self {
        Self {
            file,
            used: HashSet::new(),
        }
    }

    pub fn tensor(&mut self, name: &str, shape: &[usize]) -> Result<Tensor> {
        self.optional(name, shape)?
            .ok_or_else(|| EngineError::unsupported(format!("tensor {name} is missing")))
    }

    pub fn optional(&mut self, name: &str, shape: &[usize]) -> Result<Option<Tensor>> {
        let Some(tensor) = self.file.find(name) else {
            return Ok(None);
        };
        let expected: Vec<u64> = shape.iter().map(|&size| size as u64).collect();
        if tensor.dims != expected {
            return Err(EngineError::unsupported(format!(
                "tensor {name} has shape {:?}, expected {shape:?}",
                tensor.dims
            )));
        }
        self.used.insert(name.to_owned());
        Ok(Some(tensor.clone()))
    }

    /// Fails if the file has tensors nobody asked for. Ignoring them would give wrong answers.
    pub fn finish(self) -> Result<()> {
        let mut unused: Vec<&str> = self
            .file
            .tensors()
            .map(|tensor| tensor.name.as_str())
            .filter(|name| !self.used.contains(*name))
            .collect();
        unused.sort_unstable();
        match unused.first() {
            None => Ok(()),
            Some(first) => Err(EngineError::unsupported(format!(
                "{} tensors have no known use, first {first}",
                unused.len()
            ))),
        }
    }
}
