//! What the model remembers about one text.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use contracts::{EngineError, ErrorCode, Result};

pub struct Sequence {
    /// Tokens the model has read.
    length: usize,
    /// The most tokens it can read. The memory for all of them is reserved at the start.
    capacity: usize,
    pub(crate) layers: Vec<LayerState>,
    /// A place in the text to go back to, and the state there.
    mark: Option<(usize, Checkpoint)>,
    prefix: Option<(usize, Checkpoint)>,
    stop: Arc<AtomicBool>,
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
            mark: None,
            prefix: None,
            stop: Arc::default(),
        }
    }

    /// Steps fail with `Cancelled` once `stop` is set. The text stays as it was before the step.
    pub fn stop_on(&mut self, stop: Arc<AtomicBool>) {
        self.stop = stop;
    }

    pub(crate) fn check_stop(&self) -> Result<()> {
        if self.stop.load(Ordering::Relaxed) {
            return Err(EngineError::new(ErrorCode::Cancelled, "stopped on request"));
        }
        Ok(())
    }

    /// The length of the text at the marked place.
    pub fn marked(&self) -> Option<usize> {
        self.mark.as_ref().map(|(length, _)| *length)
    }

    /// A stable system message can outlive multiple different user turns.
    pub fn prefix(&self) -> usize {
        self.prefix.as_ref().map_or(0, |p| p.0)
    }

    pub(crate) fn save_prefix(&mut self) {
        self.prefix = Some((self.length, self.checkpoint()));
    }

    pub(crate) fn restore_prefix(&mut self) -> Result<()> {
        let (length, checkpoint) = self
            .prefix
            .take()
            .ok_or_else(|| EngineError::invalid_request("missing prefix"))?;
        self.mark = None;
        self.length = length;
        self.restore(&checkpoint);
        self.prefix = Some((length, checkpoint));
        Ok(())
    }

    /// Marks the end of the text as the place to go back to, instead of an earlier one.
    pub(crate) fn mark(&mut self) {
        self.mark = Some((self.length, self.checkpoint()));
    }

    /// Forgets everything after the mark, which stays.
    pub(crate) fn rewind(&mut self) -> Result<()> {
        let Some((length, checkpoint)) = self.mark.take() else {
            return Err(EngineError::invalid_request("no place is marked"));
        };
        self.length = length;
        self.restore(&checkpoint);
        if self.prefix() > length {
            self.prefix = None;
        }
        self.mark = Some((length, checkpoint));
        Ok(())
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

    pub(crate) fn restore(&mut self, checkpoint: &Checkpoint) {
        for (layer, saved) in self.layers.iter_mut().zip(&checkpoint.0) {
            match (layer, saved) {
                (LayerState::Attention { keys, values }, SavedLayer::Attention(length)) => {
                    keys.truncate(*length);
                    values.truncate(*length);
                }
                (LayerState::ShortConv { recent }, SavedLayer::ShortConv(old)) => {
                    recent.clone_from(old);
                }
                _ => unreachable!("a checkpoint has the same layers as its sequence"),
            }
        }
    }
}
