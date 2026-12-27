//! Multiplies packed weight matrices without unpacking them as a whole.
//!
//! Only one row per thread is unpacked at a time. A fully unpacked model would need about
//! seven times its file size in memory.

use artifacts::Encoding;
use contracts::{EngineError, Result};
use rayon::prelude::*;

use crate::decode::{Decoder, decoder};
use crate::math::dot;
use crate::packed::{Input, product};

/// Rows one thread takes at a time.
const ROWS_PER_TASK: usize = 16;

/// A weight matrix in its packed form. It maps `columns` inputs to `rows` outputs.
pub struct Matrix {
    encoding: Encoding,
    packed: Vec<u8>,
    row_bytes: usize,
    rows: usize,
    columns: usize,
    decode: Decoder,
}

impl Matrix {
    /// The bytes of the file.
    pub fn packed(&self) -> &[u8] {
        &self.packed
    }

    /// Consume an evicted matrix so its allocation can receive another full read.
    #[cfg(feature = "gpu")]
    pub fn into_packed(self) -> Vec<u8> {
        self.packed
    }

    pub fn new(encoding: Encoding, columns: usize, rows: usize, packed: Vec<u8>) -> Result<Matrix> {
        let row_bytes = encoding.row_bytes(columns as u64)? as usize;
        if row_bytes.checked_mul(rows) != Some(packed.len()) {
            return Err(EngineError::invalid_artifact(format!(
                "a {} matrix of {columns} columns and {rows} rows does not have {} bytes",
                encoding.name,
                packed.len()
            )));
        }
        Ok(Self {
            encoding,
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
        let cpu = pulp::Arch::new();
        if count == 0 {
            return Vec::new();
        }
        // Unpacking a row only pays if several inputs share it.
        if count == 1
            && let Some(product) = product(self.encoding)
        {
            let input = Input::new(inputs);
            let mut results = vec![0.0; self.rows];
            results
                .par_chunks_mut(ROWS_PER_TASK)
                .zip(self.tasks())
                .for_each(|(results, rows)| product(rows, &input, results));
            return results;
        }

        // A small router during decode otherwise wakes the pool for only
        // two to four tasks.
        if count == 1 && self.rows <= 64 && self.columns <= 4096 {
            return cpu.dispatch(|| {
                let mut weights = vec![0.0; self.columns];
                (0..self.rows)
                    .map(|row| {
                        self.decode_row(row, &mut weights);
                        dot(&weights, inputs)
                    })
                    .collect()
            });
        }

        // Filled row by row, so threads write to separate parts.
        let mut by_row = vec![0.0; self.rows * count];
        by_row
            .par_chunks_mut(ROWS_PER_TASK * count)
            .enumerate()
            .for_each_init(
                || vec![0.0; self.columns],
                |weights, (task, outputs)| {
                    cpu.dispatch(|| {
                        for (index, outputs) in outputs.chunks_exact_mut(count).enumerate() {
                            self.decode_row(task * ROWS_PER_TASK + index, weights);
                            for (output, input) in
                                outputs.iter_mut().zip(inputs.chunks(self.columns))
                            {
                                *output = dot(weights, input);
                            }
                        }
                    })
                },
            );
        if count == 1 {
            return by_row;
        }

        let mut by_input = vec![0.0; by_row.len()];
        for (input, outputs) in by_input.chunks_exact_mut(self.rows).enumerate() {
            for (output, row) in outputs.iter_mut().zip(by_row.chunks_exact(count)) {
                *output = row[input];
            }
        }
        by_input
    }

    /// `silu(gate(x)) * up(x)`, where this matrix is the gate.
    pub fn gated(&self, up: &Self, x: &[f32]) -> Vec<f32> {
        assert_eq!((self.rows, self.columns), (up.rows, up.columns));
        let gated = |gate: &mut [f32], up: &[f32]| {
            for (gate, up) in gate.iter_mut().zip(up) {
                *gate = crate::silu(*gate) * up;
            }
        };
        if x.len() == self.columns
            && let (Some(gate_product), Some(up_product)) =
                (product(self.encoding), product(up.encoding))
        {
            let input = Input::new(x);
            let mut results = vec![0.0; self.rows];
            results
                .par_chunks_mut(ROWS_PER_TASK)
                .zip(self.tasks().zip(up.tasks()))
                .for_each(|(results, (gate_rows, up_rows))| {
                    let mut up = [0.0; ROWS_PER_TASK];
                    let up = &mut up[..results.len()];
                    gate_product(gate_rows, &input, results);
                    up_product(up_rows, &input, up);
                    gated(results, up);
                });
            return results;
        }
        let mut gate = self.multiply(x);
        gated(&mut gate, &up.multiply(x));
        gate
    }

    /// The packed rows of each task.
    fn tasks(&self) -> rayon::slice::Chunks<'_, u8> {
        self.packed.par_chunks(ROWS_PER_TASK * self.row_bytes)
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
    fn small_router_matches_batched_reduction_at_cutoff() {
        for rows in [32, 64, 65] {
            let packed = (0..rows * 129)
                .flat_map(|i| ((i % 7) as f32 / 7.).to_le_bytes())
                .collect();
            let router = Matrix::new(Encoding::F32, 129, rows, packed).unwrap();
            let x = vec![0.123; 129];
            assert_eq!(router.multiply(&x), router.multiply(&x.repeat(2))[..rows]);
        }
    }

    #[test]
    fn packed_products_match_the_unpacked_rows() {
        for (encoding, bytes) in [(Encoding::Q4_K, 144), (Encoding::Q6_K, 210)] {
            // Every byte takes many values, so each group has its own scale, offset and numbers.
            let mut state = 1_u32;
            let mut packed: Vec<u8> = std::iter::repeat_with(|| {
                state = state.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
                (state >> 24) as u8
            })
            .take(66 * 3 * bytes)
            .collect();
            // The 16-bit scales become small ordinary numbers of both signs.
            for (index, block) in packed.chunks_exact_mut(bytes).enumerate() {
                let scale = [index as u8, 40 + 128 * (index % 2) as u8];
                if bytes == 144 {
                    block[..2].copy_from_slice(&scale);
                    block[2..4].copy_from_slice(&[7, 44]);
                } else {
                    block[208..].copy_from_slice(&scale);
                }
            }
            let up = Matrix::new(encoding, 768, 33, packed.split_off(33 * 3 * bytes)).unwrap();
            let gate = Matrix::new(encoding, 768, 33, packed).unwrap();
            let x: Vec<f32> = (0..768).map(|i| (i as f32).sin()).collect();

            // The size of the numbers that are added up, not of the sum, sets the rounding error.
            let near = |value: f32, row: &[f32], expected: f32| {
                let size: f32 = row.iter().zip(&x).map(|(w, x)| (w * x).abs()).sum();
                assert!(
                    (value - expected).abs() <= 1e-5 * size,
                    "{value} instead of {expected}, size {size}"
                );
            };
            let (gates, ups) = (gate.multiply(&x), up.multiply(&x));
            for index in 0..33 {
                for (matrix, values) in [(&gate, &gates), (&up, &ups)] {
                    let row = matrix.row(index);
                    near(values[index], &row, dot(&row, &x));
                }
            }
            let expected: Vec<f32> = gates
                .iter()
                .zip(&ups)
                .map(|(gate, up)| crate::silu(*gate) * up)
                .collect();
            assert_eq!(gate.gated(&up, &x), expected);
        }
    }

    #[test]
    fn several_inputs_give_the_same_result_as_one_at_a_time() {
        // 40 rows, more than one task.
        let (columns, rows) = (3, 40);
        let weights: Vec<f32> = (0..columns * rows).map(|n| n as f32 - 50.0).collect();
        let packed: Vec<u8> = weights.iter().flat_map(|w| w.to_le_bytes()).collect();
        let matrix = Matrix::new(Encoding::F32, columns, rows, packed).unwrap();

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
        assert!(Matrix::new(Encoding::F32, 2, 2, vec![0; 15]).is_err());
        assert!(Matrix::new(Encoding::F32, usize::MAX, 2, vec![]).is_err());
        let q8_0 = Encoding::from_id(8).unwrap();
        let error = Matrix::new(q8_0, 32, 1, vec![0; 34]).err().unwrap();
        assert_eq!(error.code, contracts::ErrorCode::Unsupported);
    }
}
