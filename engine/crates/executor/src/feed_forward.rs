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

#[cfg(feature = "gpu")]
pub(crate) mod device {
    use super::*;
    use kernels::gpu::{Gpu, Resident};
    pub struct Expert {
        gate: Resident,
        up: Resident,
        down: Resident,
    }

    impl Expert {
        pub fn upload(gpu: &Gpu, expert: &Dense) -> Result<Self> {
            Ok(Self {
                gate: gpu.upload(&expert.gate)?,
                up: gpu.upload(&expert.up)?,
                down: gpu.upload(&expert.down)?,
            })
        }
        pub fn forward(&self, gpu: &Gpu, x: &[f32]) -> Result<Vec<f32>> {
            let mut inner = gpu.multiply(&self.gate, x)?;
            for (value, up) in inner.iter_mut().zip(gpu.multiply(&self.up, x)?) {
                *value = silu(*value) * up;
            }
            gpu.multiply(&self.down, &inner)
        }
    }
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
