//! The one error type of the engine.
//!
//! An error says what went wrong and where. Each layer that knows more about the place adds it
//! with [`Context::at`], so the final text reads from the outside in:
//!
//! ```text
//! UNSUPPORTED: model.gguf: tensor blk.3.ffn_up_exps.weight: encoding 41 is not known
//! ```

use std::fmt;

pub type Result<T> = std::result::Result<T, EngineError>;

/// The category of an error. Callers decide what to do from this, never from the message.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ErrorCode {
    /// The caller asked for something that makes no sense.
    InvalidRequest,
    /// The model file is damaged or breaks its own format.
    InvalidArtifact,
    /// The model file is valid, but this engine cannot run it.
    Unsupported,
    /// Reading a file failed.
    Io,
    /// There is not enough memory.
    DoesNotFit,
    /// The text is longer than the space reserved for it.
    ContextExceeded,
    /// The calculation failed.
    ExecutionFailed,
    /// The caller no longer wants the answer.
    Cancelled,
}

impl ErrorCode {
    pub fn name(self) -> &'static str {
        match self {
            ErrorCode::InvalidRequest => "INVALID_REQUEST",
            ErrorCode::InvalidArtifact => "INVALID_ARTIFACT",
            ErrorCode::Unsupported => "UNSUPPORTED",
            ErrorCode::Io => "IO",
            ErrorCode::DoesNotFit => "DOES_NOT_FIT",
            ErrorCode::ContextExceeded => "CONTEXT_EXCEEDED",
            ErrorCode::ExecutionFailed => "EXECUTION_FAILED",
            ErrorCode::Cancelled => "CANCELLED",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EngineError {
    pub code: ErrorCode,
    pub message: String,
}

impl EngineError {
    pub fn new(code: ErrorCode, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }

    pub fn invalid_request(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::InvalidRequest, message)
    }

    pub fn invalid_artifact(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::InvalidArtifact, message)
    }

    pub fn unsupported(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::Unsupported, message)
    }
}

impl From<std::io::Error> for EngineError {
    fn from(error: std::io::Error) -> Self {
        Self::new(ErrorCode::Io, error.to_string())
    }
}

impl fmt::Display for EngineError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.code.name(), self.message)
    }
}

impl std::error::Error for EngineError {}

/// Adds the place where an error happened.
pub trait Context<T> {
    fn at(self, place: impl fmt::Display) -> Result<T>;
}

impl<T, E: Into<EngineError>> Context<T> for std::result::Result<T, E> {
    fn at(self, place: impl fmt::Display) -> Result<T> {
        self.map_err(|error| {
            let error = error.into();
            EngineError::new(error.code, format!("{place}: {}", error.message))
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn places_read_from_the_outside_in() {
        let inner: Result<()> = Err(EngineError::unsupported("encoding 41 is not known"));
        let error = inner.at("tensor a.weight").at("model.gguf").unwrap_err();
        assert_eq!(error.code, ErrorCode::Unsupported);
        assert_eq!(
            error.to_string(),
            "UNSUPPORTED: model.gguf: tensor a.weight: encoding 41 is not known"
        );
    }

    #[test]
    fn io_errors_keep_their_category() {
        let missing = std::fs::File::open("no such file").at("model.gguf");
        assert_eq!(missing.unwrap_err().code, ErrorCode::Io);
    }
}
