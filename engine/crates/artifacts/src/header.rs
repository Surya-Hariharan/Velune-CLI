//! Reads the basic GGUF values one after another: numbers, text and lists.
//!
//! A damaged file can claim any length, so nothing is allocated from a claimed length before it
//! has been compared with a limit.

use std::io::{self, BufReader, Read};

use contracts::{Context, EngineError, Result};

use crate::blob::Blob;
use crate::metadata::Value;

const MAX_HEADER_BYTES: u64 = 64 << 20;
const MAX_TEXT_BYTES: u64 = 16 << 20;
const MAX_LIST_VALUES: u64 = 4_000_000;

/// GGUF's number for each type of metadata value.
mod value_type {
    pub const TEXT: u32 = 8;
    pub const LIST: u32 = 9;
}

pub(crate) struct HeaderReader<'a> {
    input: BufReader<BlobStream<'a>>,
    position: u64,
}

impl<'a> HeaderReader<'a> {
    pub fn new(blob: &'a Blob) -> Self {
        Self {
            input: BufReader::with_capacity(1 << 20, BlobStream { blob, offset: 0 }),
            position: 0,
        }
    }

    /// Bytes read so far.
    pub fn position(&self) -> u64 {
        self.position
    }

    pub fn u32(&mut self) -> Result<u32> {
        Ok(u32::from_le_bytes(self.bytes()?))
    }

    pub fn u64(&mut self) -> Result<u64> {
        Ok(u64::from_le_bytes(self.bytes()?))
    }

    pub fn text(&mut self) -> Result<String> {
        let start = self.position;
        let len = self.u64()?;
        if len > MAX_TEXT_BYTES {
            return Err(EngineError::invalid_artifact(format!(
                "text at byte {start} claims {len} bytes, more than {MAX_TEXT_BYTES}"
            )));
        }
        let mut bytes = vec![0; len as usize];
        self.fill(&mut bytes)?;
        String::from_utf8(bytes).map_err(|_| {
            EngineError::invalid_artifact(format!("text at byte {start} is not valid UTF-8"))
        })
    }

    /// A metadata value with its type in front of it.
    pub fn value(&mut self) -> Result<Value> {
        let kind = self.u32()?;
        if kind == value_type::LIST {
            self.list()
        } else {
            self.single_value(kind)
        }
    }

    fn list(&mut self) -> Result<Value> {
        let start = self.position;
        let kind = self.u32()?;
        let len = self.u64()?;
        if kind == value_type::LIST {
            return Err(EngineError::invalid_artifact(format!(
                "list at byte {start} contains lists"
            )));
        }
        if len > MAX_LIST_VALUES {
            return Err(EngineError::invalid_artifact(format!(
                "list at byte {start} claims {len} values, more than {MAX_LIST_VALUES}"
            )));
        }
        let mut values = Vec::new();
        for _ in 0..len {
            values.push(self.single_value(kind)?);
        }
        Ok(Value::List(values))
    }

    fn single_value(&mut self, kind: u32) -> Result<Value> {
        let start = self.position;
        Ok(match kind {
            0 => Value::Integer(u8::from_le_bytes(self.bytes()?).into()),
            1 => Value::Integer(i8::from_le_bytes(self.bytes()?).into()),
            2 => Value::Integer(u16::from_le_bytes(self.bytes()?).into()),
            3 => Value::Integer(i16::from_le_bytes(self.bytes()?).into()),
            4 => Value::Integer(u32::from_le_bytes(self.bytes()?).into()),
            5 => Value::Integer(i32::from_le_bytes(self.bytes()?).into()),
            6 => Value::Float(f32::from_le_bytes(self.bytes()?).into()),
            7 => match self.bytes::<1>()? {
                [0] => Value::Bool(false),
                [1] => Value::Bool(true),
                [other] => {
                    return Err(EngineError::invalid_artifact(format!(
                        "true/false value at byte {start} is {other}"
                    )));
                }
            },
            value_type::TEXT => Value::Text(self.text()?),
            10 => Value::Integer(u64::from_le_bytes(self.bytes()?).into()),
            11 => Value::Integer(i64::from_le_bytes(self.bytes()?).into()),
            12 => Value::Float(f64::from_le_bytes(self.bytes()?)),
            _ => {
                return Err(EngineError::invalid_artifact(format!(
                    "metadata type {kind} before byte {start} is not known"
                )));
            }
        })
    }

    fn bytes<const N: usize>(&mut self) -> Result<[u8; N]> {
        let mut bytes = [0; N];
        self.fill(&mut bytes)?;
        Ok(bytes)
    }

    fn fill(&mut self, bytes: &mut [u8]) -> Result<()> {
        let start = self.position;
        let end = start + bytes.len() as u64;
        if end > MAX_HEADER_BYTES {
            return Err(EngineError::invalid_artifact(format!(
                "the header is longer than {MAX_HEADER_BYTES} bytes"
            )));
        }
        self.input.read_exact(bytes).map_err(|error| {
            if error.kind() == io::ErrorKind::UnexpectedEof {
                EngineError::invalid_artifact(format!("the file ends inside the header at {start}"))
            } else {
                error.into()
            }
        })?;
        self.position = end;
        Ok(())
    }
}

/// Lets the standard buffered reader read a [`Blob`] from start to end.
struct BlobStream<'a> {
    blob: &'a Blob,
    offset: u64,
}

impl Read for BlobStream<'_> {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        let left = self.blob.len().saturating_sub(self.offset);
        let count = buffer.len().min(left.try_into().unwrap_or(usize::MAX));
        self.blob
            .read_exact_at(&mut buffer[..count], self.offset)
            .at("header")
            .map_err(io::Error::other)?;
        self.offset += count as u64;
        Ok(count)
    }
}
