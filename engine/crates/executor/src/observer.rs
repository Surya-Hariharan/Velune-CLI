//! Lets a caller watch a calculation, or stop it.

use contracts::Result;

/// Called after each stage of each layer with the stage's result, all tokens in order.
///
/// Returning an error stops the calculation. The sequence is then as it was before the step.
pub trait Observer {
    fn stage(&mut self, layer: usize, name: &str, values: &[f32]) -> Result<()>;
}

/// Watches nothing.
impl Observer for () {
    fn stage(&mut self, _layer: usize, _name: &str, _values: &[f32]) -> Result<()> {
        Ok(())
    }
}
