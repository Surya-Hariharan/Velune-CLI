//! The named values in the header of a model file.

use std::collections::HashMap;

use contracts::{EngineError, Result};

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    /// Any whole number. Every GGUF integer type fits.
    Integer(i128),
    /// Any fraction. An `f32` converts to `f64` without loss.
    Float(f64),
    Bool(bool),
    Text(String),
    List(Vec<Value>),
}

#[derive(Debug, Default)]
pub struct Metadata {
    values: HashMap<String, Value>,
}

impl Metadata {
    pub(crate) fn insert(&mut self, key: String, value: Value) -> Result<()> {
        if self.values.contains_key(&key) {
            return Err(EngineError::invalid_artifact(format!(
                "metadata {key} appears twice"
            )));
        }
        self.values.insert(key, value);
        Ok(())
    }

    pub fn len(&self) -> usize {
        self.values.len()
    }

    pub fn is_empty(&self) -> bool {
        self.values.is_empty()
    }

    pub fn keys(&self) -> impl Iterator<Item = &str> {
        self.values.keys().map(String::as_str)
    }

    /// The value, or `None` when the file does not have it.
    pub fn get(&self, key: &str) -> Option<&Value> {
        self.values.get(key)
    }

    pub fn u64(&self, key: &str) -> Result<u64> {
        whole_number(key, self.required(key)?)
    }

    pub fn f32(&self, key: &str) -> Result<f32> {
        match self.required(key)? {
            Value::Float(value) if value.is_finite() => Ok(*value as f32),
            _ => Err(wrong_type(key, "a finite fraction")),
        }
    }

    pub fn text(&self, key: &str) -> Result<&str> {
        match self.required(key)? {
            Value::Text(value) => Ok(value),
            _ => Err(wrong_type(key, "text")),
        }
    }

    pub fn list(&self, key: &str) -> Result<&[Value]> {
        match self.required(key)? {
            Value::List(values) => Ok(values),
            _ => Err(wrong_type(key, "a list")),
        }
    }

    /// One number for each layer. A single number in the file applies to every layer.
    pub fn u64_per_layer(&self, key: &str, layers: usize) -> Result<Vec<u64>> {
        match self.required(key)? {
            Value::List(values) if values.len() == layers => values
                .iter()
                .map(|value| whole_number(key, value))
                .collect(),
            Value::List(values) => Err(EngineError::invalid_artifact(format!(
                "metadata {key} has {} entries for {layers} layers",
                values.len()
            ))),
            value => Ok(vec![whole_number(key, value)?; layers]),
        }
    }

    fn required(&self, key: &str) -> Result<&Value> {
        self.get(key)
            .ok_or_else(|| EngineError::invalid_artifact(format!("metadata {key} is missing")))
    }
}

fn whole_number(key: &str, value: &Value) -> Result<u64> {
    match value {
        Value::Integer(number) => {
            u64::try_from(*number).map_err(|_| wrong_type(key, "zero or a positive whole number"))
        }
        _ => Err(wrong_type(key, "a whole number")),
    }
}

fn wrong_type(key: &str, expected: &str) -> EngineError {
    EngineError::invalid_artifact(format!("metadata {key} should be {expected}"))
}
