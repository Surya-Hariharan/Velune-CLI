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
        pub fn job<'a>(&'a self, x: &'a [f32]) -> kernels::gpu::ExpertInput<'a> {
            kernels::gpu::ExpertInput {
                gate: &self.gate,
                up: &self.up,
                down: &self.down,
                x,
            }
        }
        pub fn forward(&self, gpu: &Gpu, x: &[f32]) -> Result<Vec<f32>> {
            gpu.expert(&self.gate, &self.up, &self.down, x)
        }
    }
}

impl Dense {
    #[cfg(feature = "gpu")]
    pub fn device_bytes(&self) -> u64 {
        [&self.gate, &self.up, &self.down]
            .iter()
            .map(|m| m.device_bytes())
            .sum()
    }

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
