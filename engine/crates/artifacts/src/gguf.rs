//! Opens a GGUF version 3 file and checks its header.
//!
//! The layout of a file is:
//!
//! ```text
//! "GGUF" | version | tensor count | metadata count
//! metadata:  name, type, value            (repeated)
//! tensors:   name, dimensions, encoding, offset  (repeated)
//! padding up to `general.alignment`
//! tensor data: each tensor starts at "data start + its offset"
//! ```

use std::collections::HashMap;
use std::path::Path;

use contracts::{Context, EngineError, Result};

use crate::blob::Blob;
use crate::encoding::Encoding;
use crate::header::HeaderReader;
use crate::metadata::Metadata;

const MAX_METADATA: u64 = 65_536;
const MAX_TENSORS: u64 = 200_000;
const MAX_DIMENSIONS: u32 = 4;
const DEFAULT_ALIGNMENT: u64 = 32;
const MAX_ALIGNMENT: u64 = 4096;

/// Where one tensor is and how to read it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Tensor {
    pub name: String,
    /// Fastest-changing dimension first: `[values in a row, rows, ...]`.
    pub dims: Vec<u64>,
    pub encoding: Encoding,
    /// First byte in the file.
    pub offset: u64,
    /// Total length in bytes.
    pub bytes: u64,
    /// Length of one row in bytes.
    pub row_bytes: u64,
}

impl Tensor {
    /// One slice along the last dimension, such as a single expert of a tensor that holds all of
    /// them. The slices of a tensor lie one after another in the file.
    pub fn slice(&self, index: u64) -> Result<Tensor> {
        let Some((&count, dims)) = self.dims.split_last() else {
            return Err(EngineError::invalid_request("a tensor without dimensions"));
        };
        if dims.is_empty() || index >= count {
            return Err(EngineError::invalid_request(format!(
                "tensor {} of shape {:?} has no slice {index}",
                self.name, self.dims
            )));
        }
        let bytes = self.bytes / count;
        Ok(Tensor {
            name: format!("{}[{index}]", self.name),
            dims: dims.to_vec(),
            encoding: self.encoding,
            offset: self.offset + index * bytes,
            bytes,
            row_bytes: self.row_bytes,
        })
    }
}

/// An open model file whose header passed every check.
#[derive(Debug)]
pub struct ModelFile {
    pub blob: Blob,
    pub metadata: Metadata,
    tensors: HashMap<String, Tensor>,
}

impl ModelFile {
    pub fn open(path: &Path) -> Result<Self> {
        let blob = Blob::open(path)?;
        Self::read(blob).at(path.display())
    }

    /// The tensor, or `None` when the file does not have it.
    pub fn find(&self, name: &str) -> Option<&Tensor> {
        self.tensors.get(name)
    }

    pub fn tensors(&self) -> impl ExactSizeIterator<Item = &Tensor> {
        self.tensors.values()
    }

    fn read(blob: Blob) -> Result<Self> {
        let mut header = HeaderReader::new(&blob);
        if header.u32()? != u32::from_le_bytes(*b"GGUF") {
            return Err(EngineError::invalid_artifact("this is not a GGUF file"));
        }
        let version = header.u32()?;
        if version != 3 {
            return Err(EngineError::unsupported(format!(
                "GGUF version {version}, only version 3 can be read"
            )));
        }
        let tensor_count = limited(header.u64()?, MAX_TENSORS, "tensors")?;
        let metadata_count = limited(header.u64()?, MAX_METADATA, "metadata values")?;
        if tensor_count == 0 {
            return Err(EngineError::invalid_artifact("the file has no tensors"));
        }

        let metadata = read_metadata(&mut header, metadata_count)?;
        reject_split_file(&metadata)?;
        let alignment = alignment(&metadata)?;

        let mut tensors = Vec::new();
        for index in 0..tensor_count {
            tensors.push(read_tensor(&mut header, alignment).at(format_args!("tensor {index}"))?);
        }
        let data_start = header.position().next_multiple_of(alignment);
        place_tensors(&mut tensors, data_start, blob.len())?;

        let mut by_name = HashMap::new();
        for tensor in tensors {
            if let Some(other) = by_name.insert(tensor.name.clone(), tensor) {
                return Err(EngineError::invalid_artifact(format!(
                    "tensor {} appears twice",
                    other.name
                )));
            }
        }
        Ok(Self {
            blob,
            metadata,
            tensors: by_name,
        })
    }
}

fn read_metadata(header: &mut HeaderReader, count: u64) -> Result<Metadata> {
    let mut metadata = Metadata::default();
    for index in 0..count {
        let key = header.text().at(format_args!("metadata {index}"))?;
        let value = header.value().at(format_args!("metadata {key}"))?;
        metadata.insert(key, value)?;
    }
    Ok(metadata)
}

fn reject_split_file(metadata: &Metadata) -> Result<()> {
    if metadata.get("split.count").is_some() && metadata.u64("split.count")? > 1 {
        return Err(EngineError::unsupported(
            "the model is split over several files",
        ));
    }
    Ok(())
}

fn alignment(metadata: &Metadata) -> Result<u64> {
    let key = "general.alignment";
    if metadata.get(key).is_none() {
        return Ok(DEFAULT_ALIGNMENT);
    }
    let alignment = metadata.u64(key)?;
    if !alignment.is_power_of_two() || alignment > MAX_ALIGNMENT {
        return Err(EngineError::invalid_artifact(format!(
            "metadata {key} is {alignment}, not a power of two up to {MAX_ALIGNMENT}"
        )));
    }
    Ok(alignment)
}

/// Reads one tensor entry. Its `offset` still counts from the start of the tensor data.
fn read_tensor(header: &mut HeaderReader, alignment: u64) -> Result<Tensor> {
    let name = header.text()?;
    let dimensions = header.u32().at(&name)?;
    if !(1..=MAX_DIMENSIONS).contains(&dimensions) {
        return Err(EngineError::invalid_artifact(format!(
            "{name}: {dimensions} dimensions, expected 1 to {MAX_DIMENSIONS}"
        )));
    }
    let mut dims = Vec::new();
    for _ in 0..dimensions {
        dims.push(header.u64().at(&name)?);
    }
    let encoding = Encoding::from_id(header.u32().at(&name)?).at(&name)?;
    let offset = header.u64().at(&name)?;

    if dims.contains(&0) {
        return Err(EngineError::invalid_artifact(format!(
            "{name}: shape {dims:?} is empty"
        )));
    }
    if !offset.is_multiple_of(alignment) {
        return Err(EngineError::invalid_artifact(format!(
            "{name}: offset {offset} is not a multiple of {alignment}"
        )));
    }
    let row_bytes = encoding.row_bytes(dims[0]).at(&name)?;
    let bytes = dims[1..]
        .iter()
        .try_fold(row_bytes, |total, dim| total.checked_mul(*dim))
        .ok_or_else(|| {
            EngineError::invalid_artifact(format!("{name}: the size of {dims:?} overflows"))
        })?;
    Ok(Tensor {
        name,
        dims,
        encoding,
        offset,
        bytes,
        row_bytes,
    })
}

/// Turns each offset into a position in the file, and checks that every tensor lies inside the
/// file without touching another one.
fn place_tensors(tensors: &mut [Tensor], data_start: u64, file_len: u64) -> Result<()> {
    tensors.sort_by_key(|tensor| tensor.offset);
    let mut previous_end = data_start;
    let mut previous_name = "the header";
    for tensor in tensors {
        let range = data_start
            .checked_add(tensor.offset)
            .and_then(|start| Some((start, start.checked_add(tensor.bytes)?)));
        let Some((start, end)) = range else {
            return Err(EngineError::invalid_artifact(format!(
                "tensor {}: its position overflows",
                tensor.name
            )));
        };
        if start < previous_end {
            return Err(EngineError::invalid_artifact(format!(
                "tensor {} starts at byte {start}, inside {previous_name}",
                tensor.name
            )));
        }
        if end > file_len {
            return Err(EngineError::invalid_artifact(format!(
                "tensor {} ends at byte {end}, after the end of the file at {file_len}",
                tensor.name
            )));
        }
        tensor.offset = start;
        previous_end = end;
        previous_name = &tensor.name;
    }
    Ok(())
}

fn limited(count: u64, limit: u64, what: &str) -> Result<u64> {
    if count > limit {
        return Err(EngineError::invalid_artifact(format!(
            "the file claims {count} {what}, more than {limit}"
        )));
    }
    Ok(count)
}
