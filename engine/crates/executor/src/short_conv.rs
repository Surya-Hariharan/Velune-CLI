//! Short convolution: each token combines the last few tokens, itself included.

use artifacts::Blob;
use contracts::Result;
use families::ShortConvSpec;
use kernels::Matrix;

use crate::sequence::LayerState;
use crate::weights::{load_matrix, load_values};

pub struct ShortConv {
    width: usize,
    /// Tokens in each sum.
    length: usize,
    input: Matrix,
    /// `length` numbers for each number of the width, oldest token first.
    kernel: Vec<f32>,
    output: Matrix,
}

impl ShortConv {
    pub fn load(blob: &Blob, spec: &ShortConvSpec) -> Result<Self> {
        let input = load_matrix(blob, &spec.input)?;
        Ok(Self {
            width: input.columns(),
            length: spec.length,
            input,
            kernel: load_values(blob, &spec.kernel)?,
            output: load_matrix(blob, &spec.output)?,
        })
    }

    /// Before the first token, the earlier tokens count as zero.
    pub fn new_state(&self) -> LayerState {
        LayerState::ShortConv {
            recent: vec![0.0; (self.length - 1) * self.width],
        }
    }

    /// `x` holds new tokens. `recent` holds the inputs of the `length - 1` tokens before them.
    pub fn forward(&self, x: &[f32], recent: &mut Vec<f32>) -> Vec<f32> {
        let width = self.width;
        let mixed = self.input.multiply(x);

        // The first and third part of each token make the input of the sum.
        let mut inputs = std::mem::take(recent);
        for token in mixed.chunks_exact(3 * width) {
            let (gate, value) = (&token[..width], &token[2 * width..]);
            inputs.extend(gate.iter().zip(value).map(|(gate, value)| gate * value));
        }

        // The second part scales the result.
        let mut sums = Vec::with_capacity(x.len());
        for (index, token) in mixed.chunks_exact(3 * width).enumerate() {
            let window = &inputs[index * width..][..self.length * width];
            for (i, scale) in token[width..2 * width].iter().enumerate() {
                let kernel = &self.kernel[i * self.length..][..self.length];
                let sum: f32 = kernel
                    .iter()
                    .enumerate()
                    .map(|(age, weight)| weight * window[age * width + i])
                    .sum();
                sums.push(scale * sum);
            }
        }

        *recent = inputs.split_off(inputs.len() - (self.length - 1) * width);
        self.output.multiply(&sums)
    }
}
