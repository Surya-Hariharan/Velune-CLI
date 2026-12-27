//! An ordinary feed-forward network. An expert is one of these too.

use artifacts::Blob;
use contracts::Result;
use families::DenseSpec;
use kernels::Matrix;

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
        run([&self.gate, &self.up, &self.down], x)
    }
}

pub fn run([gate, up, down]: [&Matrix; 3], x: &[f32]) -> Vec<f32> {
    down.multiply(&gate.gated(up, x))
}
