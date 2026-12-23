//! An ordinary feed-forward network. An expert is one of these too.

use artifacts::Blob;
use contracts::Result;
use families::DenseSpec;
use kernels::{Matrix, silu};

use crate::weights::load_matrix;

pub struct Dense {
    gate: Matrix,
    up: Matrix,
    down: Matrix,
}

impl Dense {
    pub fn load(blob: &Blob, spec: &DenseSpec) -> Result<Self> {
        Ok(Self {
            gate: load_matrix(blob, &spec.gate)?,
            up: load_matrix(blob, &spec.up)?,
            down: load_matrix(blob, &spec.down)?,
        })
    }

    /// `down(silu(gate(x)) * up(x))`
    pub fn forward(&self, x: &[f32]) -> Vec<f32> {
        let mut inner = self.gate.multiply(x);
        for (inner, up) in inner.iter_mut().zip(self.up.multiply(x)) {
            *inner = silu(*inner) * up;
        }
        self.down.multiply(&inner)
    }
}
