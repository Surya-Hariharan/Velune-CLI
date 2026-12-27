//! Reads model files. Nothing here writes to a file or knows what a tensor is used for.
//!
//! Start with [`ModelFile::open`]: it checks the whole header, so later code can trust every
//! tensor's shape, encoding and byte range.

mod blob;
mod encoding;
mod gguf;
mod header;
mod metadata;

pub use blob::Blob;
pub use encoding::Encoding;
pub use gguf::{ModelFile, Tensor};
pub use metadata::{Metadata, Value};
