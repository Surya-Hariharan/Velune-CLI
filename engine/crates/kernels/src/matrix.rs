//! Multiplies packed weight matrices without unpacking them as a whole.
//!
//! Only one row per thread is unpacked at a time. A fully unpacked model would need about
//! seven times its file size in memory.

use artifacts::Encoding;
use contracts::{EngineError, Result};
use rayon::prelude::*;

use crate::decode::{Decoder, decoder, dot_q4_k, dot_q6_k};
use crate::math::dot;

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
    #[cfg(feature = "gpu")]
    pub fn device_bytes(&self) -> u64 {
        self.packed.len().next_multiple_of(4) as u64
    }

    #[cfg(feature = "gpu")]
    pub(crate) fn packed_data(&self) -> (&[u8], Encoding) {
        (&self.packed, self.encoding)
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
        // Accumulate directly from packed blocks for single-token inference.
        // Prefill still unpacks a complete row once across all prompt tokens.
        if count == 1 {
            match self.encoding {
                Encoding::Q4_K => return self.packed_vector::<144>(inputs, dot_q4_k),
                Encoding::Q6_K => return self.packed_vector::<210>(inputs, dot_q6_k),
                _ => {}
            }
        }

        // A small router during decode otherwise wakes the pool for only
        // two to four tasks. Keep packed Q4/Q6 on their specialized paths.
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

    /// Compute SiLU(gate) * up. A single packed row pair shares the input
    /// traversal, scheduling and output allocation without reordering either sum.
    pub fn gated(&self, up: &Self, x: &[f32]) -> Vec<f32> {
        assert_eq!((self.rows, self.columns), (up.rows, up.columns));
        if self.encoding == up.encoding && x.len() == self.columns {
            match self.encoding {
                Encoding::Q4_K => return self.packed_pair::<144>(up, x, dot_q4_k),
                Encoding::Q6_K => return self.packed_pair::<210>(up, x, dot_q6_k),
                _ => {}
            }
        }
        let mut gate = self.multiply(x);
        for (g, u) in gate.iter_mut().zip(up.multiply(x)) {
            *g = crate::silu(*g) * u;
        }
        gate
    }

    fn packed_pair<const BYTES: usize>(
        &self,
        up: &Self,
        x: &[f32],
        accumulate: impl Fn(&[u8; BYTES], &[f32; 256], &mut [f32; 8]) + Sync,
    ) -> Vec<f32> {
        let arch = pulp::Arch::new();
        self.packed
            .par_chunks_exact(self.row_bytes)
            .zip(up.packed.par_chunks_exact(self.row_bytes))
            .with_min_len(ROWS_PER_TASK)
            .map(|(g, u)| {
                arch.dispatch(|| {
                    let mut gate = [0.0; 8];
                    let mut value = [0.0; 8];
                    for ((a, b), input) in g
                        .as_chunks::<BYTES>()
                        .0
                        .iter()
                        .zip(u.as_chunks::<BYTES>().0)
                        .zip(x.as_chunks::<256>().0)
                    {
                        accumulate(a, input, &mut gate);
                        accumulate(b, input, &mut value);
                    }
                    crate::silu(gate.iter().sum()) * value.iter().sum::<f32>()
                })
            })
            .collect()
    }

    fn packed_vector<const BYTES: usize>(
        &self,
        input: &[f32],
        accumulate: impl Fn(&[u8; BYTES], &[f32; 256], &mut [f32; 8]) + Sync,
    ) -> Vec<f32> {
        let cpu = pulp::Arch::new();
        self.packed
            .par_chunks_exact(self.row_bytes)
            .with_min_len(ROWS_PER_TASK)
            .map(|row| {
                cpu.dispatch(|| {
                    let mut sums = [0.0f32; 8];
                    for (block, x) in row
                        .as_chunks::<BYTES>()
                        .0
                        .iter()
                        .zip(input.as_chunks::<256>().0)
                    {
                        accumulate(block, x, &mut sums);
                    }
                    sums.iter().sum()
                })
            })
            .collect()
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
    fn packed_vector_matches_prefill_for_mixed_blocks() {
        for (encoding, bytes) in [(Encoding::Q4_K, 144), (Encoding::Q6_K, 210)] {
            let mut packed: Vec<u8> = (0..33 * 3 * bytes).map(|i| (i * 37) as u8).collect();
            for block in packed.chunks_exact_mut(bytes) {
                if bytes == 144 {
                    block[..4].copy_from_slice(&[0, 48, 0, 40]);
                } else {
                    block[208..].copy_from_slice(&[0, 40]);
                }
            }
            let matrix = Matrix::new(encoding, 768, 33, packed).unwrap();
            let x: Vec<f32> = (0..768).map(|i| (i as f32).sin()).collect();
            let reference = matrix.multiply(&x.repeat(2));
            let mut other = matrix.packed.clone();
            other.rotate_left(bytes);
            let up = Matrix::new(encoding, 768, 33, other).unwrap();
            let paired = matrix.gated(&up, &x);
            let scalar = matrix
                .multiply(&x)
                .into_iter()
                .zip(up.multiply(&x))
                .map(|(g, u)| crate::silu(g) * u)
                .collect::<Vec<_>>();
            assert_eq!(paired, scalar);
            assert_eq!(matrix.multiply(&x), reference[..33]);
            for (i, score) in reference[..33].iter().enumerate() {
                assert_eq!(*score, dot(&matrix.row(i), &x));
            }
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
