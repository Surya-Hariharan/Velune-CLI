//! Multiplies packed weight matrices without unpacking them as a whole.
//!
//! Only one row per thread is unpacked at a time. A fully unpacked model would need about
//! seven times its file size in memory.

use artifacts::Encoding;
use contracts::{EngineError, Result};
use rayon::prelude::*;

use crate::decode::{Decoder, decoder};
use crate::math::dot;

/// Rows one thread takes at a time.
const ROWS_PER_TASK: usize = 16;

/// A weight matrix in its packed form. It maps `columns` inputs to `rows` outputs.
#[derive(Clone, Copy)]
pub struct Matrix<'a> {
    packed: &'a [u8],
    row_bytes: usize,
    rows: usize,
    columns: usize,
    decode: Decoder,
}

impl<'a> Matrix<'a> {
    pub fn new(
        encoding: Encoding,
        columns: usize,
        rows: usize,
        packed: &'a [u8],
    ) -> Result<Matrix<'a>> {
        let row_bytes = encoding.row_bytes(columns as u64)? as usize;
        if row_bytes.checked_mul(rows) != Some(packed.len()) {
            return Err(EngineError::invalid_artifact(format!(
                "a {} matrix of {columns} columns and {rows} rows does not have {} bytes",
                encoding.name,
                packed.len()
            )));
        }
        Ok(Self {
            packed,
            row_bytes,
            rows,
            columns,
            decode: decoder(encoding)?,
        })
    }

    pub fn rows(&self) -> usize {
        self.rows
    }

    pub fn columns(&self) -> usize {
        self.columns
    }

    /// Unpacks one row.
    pub fn row(&self, index: usize) -> Vec<f32> {
        let mut values = vec![0.0; self.columns];
        self.decode_row(index, &mut values);
        values
    }

    /// Multiplies the matrix by several inputs, stored one after another.
    ///
    /// The outputs are stored in the same order. Each row is unpacked once for all inputs.
    pub fn multiply(&self, inputs: &[f32]) -> Vec<f32> {
        assert!(inputs.len().is_multiple_of(self.columns), "input width");
        let count = inputs.len() / self.columns;
        if count == 0 {
            return Vec::new();
        }

        // Filled row by row, so threads write to separate parts.
        let mut by_row = vec![0.0; self.rows * count];
        by_row
            .par_chunks_mut(ROWS_PER_TASK * count)
            .enumerate()
            .for_each(|(task, outputs)| {
                let mut weights = vec![0.0; self.columns];
                for (index, outputs) in outputs.chunks_exact_mut(count).enumerate() {
                    self.decode_row(task * ROWS_PER_TASK + index, &mut weights);
                    for (output, input) in outputs.iter_mut().zip(inputs.chunks(self.columns)) {
                        *output = dot(&weights, input);
                    }
                }
            });
        if count == 1 {
            return by_row;
        }

        let mut by_input = vec![0.0; by_row.len()];
        for (index, output) in by_input.iter_mut().enumerate() {
            let (input, row) = (index / self.rows, index % self.rows);
            *output = by_row[row * count + input];
        }
        by_input
    }

    fn decode_row(&self, index: usize, values: &mut [f32]) {
        let packed = &self.packed[index * self.row_bytes..][..self.row_bytes];
        (self.decode)(packed, values);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn several_inputs_give_the_same_result_as_one_at_a_time() {
        // 40 rows, more than one task.
        let (columns, rows) = (3, 40);
        let weights: Vec<f32> = (0..columns * rows).map(|n| n as f32 - 50.0).collect();
        let packed: Vec<u8> = weights.iter().flat_map(|w| w.to_le_bytes()).collect();
        let matrix = Matrix::new(Encoding::F32, columns, rows, &packed).unwrap();

        let inputs = [1.0, 2.0, 3.0, -1.0, 0.5, 4.0];
        let expected: Vec<f32> = inputs
            .chunks(columns)
            .flat_map(|input| weights.chunks(columns).map(|row| dot(row, input)))
            .collect();
        assert_eq!(matrix.multiply(&inputs), expected);
        assert_eq!(matrix.multiply(&inputs[3..]), expected[rows..]);
        assert_eq!(matrix.row(39), weights[117..]);
    }

    #[test]
    fn wrong_sizes_and_encodings_are_refused() {
        assert!(Matrix::new(Encoding::F32, 2, 2, &[0; 15]).is_err());
        assert!(Matrix::new(Encoding::F32, usize::MAX, 2, &[]).is_err());
        let q8_0 = Encoding::from_id(8).unwrap();
        let error = Matrix::new(q8_0, 32, 1, &[0; 34]).err().unwrap();
        assert_eq!(error.code, contracts::ErrorCode::Unsupported);
    }
}
