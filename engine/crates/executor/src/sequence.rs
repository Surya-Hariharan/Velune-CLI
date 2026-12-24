//! What the model remembers about one text.

use std::sync::Arc;

use contracts::{EngineError, ErrorCode, Result};

pub struct Sequence {
    /// Tokens the model has read.
    length: usize,
    /// The most tokens it can read. The memory for all of them is reserved at the start.
    capacity: usize,
    pub(crate) layers: Vec<LayerState>,
    // Drop the lease after the allocated history.
    pub(crate) owner: Arc<()>,
}

pub(crate) enum LayerState {
    /// The key and value heads of every earlier token.
    Attention { keys: Vec<f32>, values: Vec<f32> },
    /// The inputs of the last few tokens.
    ShortConv { recent: Vec<f32> },
}

/// Enough to undo a step. Attention only appends, so its old length is all that is needed.
pub(crate) struct Checkpoint(Vec<SavedLayer>);

enum SavedLayer {
    Attention(usize),
    ShortConv(Vec<f32>),
}

impl Sequence {
    pub(crate) fn new(owner: Arc<()>, capacity: usize, layers: Vec<LayerState>) -> Self {
        Self {
            owner,
            length: 0,
            capacity,
            layers,
        }
    }

    pub fn length(&self) -> usize {
        self.length
    }

    pub fn capacity(&self) -> usize {
        self.capacity
    }

    pub(crate) fn check_room(&self, tokens: usize) -> Result<()> {
        if tokens > self.capacity - self.length {
            return Err(EngineError::new(
                ErrorCode::ContextExceeded,
                format!(
                    "{tokens} more tokens do not fit after {} of {}",
                    self.length, self.capacity
                ),
            ));
        }
        Ok(())
    }

    pub(crate) fn commit(&mut self, tokens: usize) {
        self.length += tokens;
    }

    pub(crate) fn checkpoint(&self) -> Checkpoint {
        let save = |layer: &LayerState| match layer {
            LayerState::Attention { keys, .. } => SavedLayer::Attention(keys.len()),
            LayerState::ShortConv { recent } => SavedLayer::ShortConv(recent.clone()),
        };
        Checkpoint(self.layers.iter().map(save).collect())
    }

    pub(crate) fn restore(&mut self, checkpoint: Checkpoint) {
        for (layer, saved) in self.layers.iter_mut().zip(checkpoint.0) {
            match (layer, saved) {
                (LayerState::Attention { keys, values }, SavedLayer::Attention(length)) => {
                    keys.truncate(length);
                    values.truncate(length);
                }
                (LayerState::ShortConv { recent }, SavedLayer::ShortConv(old)) => *recent = old,
                _ => unreachable!("a checkpoint has the same layers as its sequence"),
            }
        }
    }
}
