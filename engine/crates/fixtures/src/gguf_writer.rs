//! Builds a GGUF file in memory.
//!
//! It deliberately shares no code with the reader in `artifacts`, so a mistake in one of them
//! shows up as a failing test. It also writes wrong values when asked, to test the reader.

use std::io::Write;

use tempfile::{NamedTempFile, TempPath};

pub enum Meta {
    U32(u32),
    F32(f32),
    Text(&'static str),
    U32List(Vec<u32>),
    TextList(Vec<String>),
}

struct TensorEntry {
    name: String,
    dims: Vec<u64>,
    encoding: u32,
    offset: u64,
}

pub struct GgufWriter {
    pub version: u32,
    /// Replaces the true tensor count, to test files that lie.
    pub claimed_tensors: Option<u64>,
    metadata: Vec<(String, Meta)>,
    tensors: Vec<TensorEntry>,
    data: Vec<u8>,
}

const ALIGNMENT: usize = 32;

impl Default for GgufWriter {
    fn default() -> Self {
        Self {
            version: 3,
            claimed_tensors: None,
            metadata: Vec::new(),
            tensors: Vec::new(),
            data: Vec::new(),
        }
    }
}

impl GgufWriter {
    pub fn meta(&mut self, key: impl Into<String>, value: Meta) -> &mut Self {
        self.metadata.push((key.into(), value));
        self
    }

    /// Adds a tensor after the ones already in the file.
    pub fn tensor(&mut self, name: &str, dims: &[u64], encoding: u32, bytes: &[u8]) -> &mut Self {
        self.data
            .resize(self.data.len().next_multiple_of(ALIGNMENT), 0);
        let offset = self.data.len() as u64;
        self.data.extend_from_slice(bytes);
        self.tensor_at(name, dims, encoding, offset)
    }

    pub fn f32_tensor(&mut self, name: &str, dims: &[u64], values: &[f32]) -> &mut Self {
        let bytes: Vec<u8> = values
            .iter()
            .flat_map(|value| value.to_le_bytes())
            .collect();
        self.tensor(name, dims, 0, &bytes)
    }

    /// Adds only the entry of a tensor, with any offset. It may be wrong on purpose.
    pub fn tensor_at(&mut self, name: &str, dims: &[u64], encoding: u32, offset: u64) -> &mut Self {
        self.tensors.push(TensorEntry {
            name: name.to_owned(),
            dims: dims.to_vec(),
            encoding,
            offset,
        });
        self
    }

    pub fn bytes(&self) -> Vec<u8> {
        let mut out = Vec::new();
        out.extend(b"GGUF");
        out.extend(self.version.to_le_bytes());
        let tensors = self.claimed_tensors.unwrap_or(self.tensors.len() as u64);
        out.extend(tensors.to_le_bytes());
        out.extend((self.metadata.len() as u64).to_le_bytes());
        for (key, value) in &self.metadata {
            write_text(&mut out, key);
            write_meta(&mut out, value);
        }
        for tensor in &self.tensors {
            write_text(&mut out, &tensor.name);
            out.extend((tensor.dims.len() as u32).to_le_bytes());
            for dim in &tensor.dims {
                out.extend(dim.to_le_bytes());
            }
            out.extend(tensor.encoding.to_le_bytes());
            out.extend(tensor.offset.to_le_bytes());
        }
        out.resize(out.len().next_multiple_of(ALIGNMENT), 0);
        out.extend(&self.data);
        out
    }

    /// Writes the file to the temporary folder. It is deleted when the result is dropped.
    pub fn save(&self) -> TempPath {
        save_bytes(&self.bytes())
    }
}

pub fn save_bytes(bytes: &[u8]) -> TempPath {
    let mut file = NamedTempFile::new().expect("create a temporary file");
    file.write_all(bytes).expect("write the temporary file");
    // Close it: the engine refuses a file that is still open for writing.
    file.into_temp_path()
}

fn write_text(out: &mut Vec<u8>, text: &str) {
    out.extend((text.len() as u64).to_le_bytes());
    out.extend(text.as_bytes());
}

fn write_meta(out: &mut Vec<u8>, value: &Meta) {
    match value {
        Meta::U32(value) => {
            out.extend(4u32.to_le_bytes());
            out.extend(value.to_le_bytes());
        }
        Meta::F32(value) => {
            out.extend(6u32.to_le_bytes());
            out.extend(value.to_le_bytes());
        }
        Meta::Text(value) => {
            out.extend(8u32.to_le_bytes());
            write_text(out, value);
        }
        Meta::U32List(values) => {
            out.extend(9u32.to_le_bytes());
            out.extend(4u32.to_le_bytes());
            out.extend((values.len() as u64).to_le_bytes());
            for value in values {
                out.extend(value.to_le_bytes());
            }
        }
        Meta::TextList(values) => {
            out.extend(9u32.to_le_bytes());
            out.extend(8u32.to_le_bytes());
            out.extend((values.len() as u64).to_le_bytes());
            for value in values {
                write_text(out, value);
            }
        }
    }
}
