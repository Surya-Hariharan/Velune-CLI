//! Types every other crate shares. This crate depends on nothing else in the workspace.

mod error;

pub use error::{Context, EngineError, ErrorCode, Result};
