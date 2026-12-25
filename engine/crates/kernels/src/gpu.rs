//! Runs the steps of a model on a graphics card.

mod graph;
mod monitor;
pub mod resident;

use contracts::{EngineError, ErrorCode};

/// The most bytes of weights that wait for the card at once.
pub const UPLOAD_BATCH: u64 = 32 << 20;

fn failure(e: impl std::fmt::Display) -> EngineError {
    EngineError::new(ErrorCode::ExecutionFailed, format!("GPU: {e}"))
}
