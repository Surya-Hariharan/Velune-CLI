//! How the numbers of a tensor are packed into bytes.
//!
//! Every encoding stores a fixed number of values in a fixed number of bytes. Knowing the size of
//! an encoding does not mean the engine can calculate with it. The `kernels` crate decides that.

use contracts::{EngineError, Result};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Encoding {
    /// The number GGUF files use for this encoding.
    pub id: u32,
    pub name: &'static str,
    /// Values in one block.
    pub block_values: u64,
    /// Bytes in one block.
    pub block_bytes: u64,
}

const fn encoding(id: u32, name: &'static str, block_values: u64, block_bytes: u64) -> Encoding {
    Encoding {
        id,
        name,
        block_values,
        block_bytes,
    }
}

impl Encoding {
    pub const F32: Encoding = encoding(0, "F32", 1, 4);
    pub const F16: Encoding = encoding(1, "F16", 1, 2);
    pub const Q4_K: Encoding = encoding(12, "Q4_K", 256, 144);
    pub const Q6_K: Encoding = encoding(14, "Q6_K", 256, 210);

    const KNOWN: &[Encoding] = &[
        Self::F32,
        Self::F16,
        encoding(2, "Q4_0", 32, 18),
        encoding(3, "Q4_1", 32, 20),
        encoding(6, "Q5_0", 32, 22),
        encoding(7, "Q5_1", 32, 24),
        encoding(8, "Q8_0", 32, 34),
        encoding(10, "Q2_K", 256, 84),
        encoding(11, "Q3_K", 256, 110),
        Self::Q4_K,
        encoding(13, "Q5_K", 256, 176),
        Self::Q6_K,
        encoding(20, "IQ4_NL", 32, 18),
        encoding(23, "IQ4_XS", 256, 136),
        encoding(30, "BF16", 1, 2),
    ];

    pub fn from_id(id: u32) -> Result<Encoding> {
        Self::KNOWN
            .iter()
            .find(|known| known.id == id)
            .copied()
            .ok_or_else(|| EngineError::unsupported(format!("tensor encoding {id} is not known")))
    }

    /// Bytes needed for one row of `values` numbers. A row must fill whole blocks.
    pub fn row_bytes(&self, values: u64) -> Result<u64> {
        if !values.is_multiple_of(self.block_values) {
            return Err(EngineError::invalid_artifact(format!(
                "a row of {values} values does not fill whole {} blocks of {}",
                self.name, self.block_values
            )));
        }
        (values / self.block_values)
            .checked_mul(self.block_bytes)
            .ok_or_else(|| EngineError::invalid_artifact("the row size overflows"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn row_sizes_come_from_whole_blocks() {
        assert_eq!(Encoding::F32.row_bytes(3).unwrap(), 12);
        assert_eq!(Encoding::Q4_K.row_bytes(2048).unwrap(), 8 * 144);
        assert_eq!(Encoding::Q6_K.row_bytes(1792).unwrap(), 7 * 210);
        assert!(Encoding::Q4_K.row_bytes(100).is_err());
        assert!(Encoding::F32.row_bytes(u64::MAX).is_err());
    }

    #[test]
    fn unknown_encodings_are_unsupported() {
        let error = Encoding::from_id(999).unwrap_err();
        assert_eq!(error.code, contracts::ErrorCode::Unsupported);
    }
}
