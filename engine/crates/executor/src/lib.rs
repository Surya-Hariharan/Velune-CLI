//! Runs a model on the processor.
//!
//! [`Model::load`] reads the weights every token needs. [`Model::advance`] feeds tokens to the
//! model and returns the scores of the next one. What the model remembers about a text is in a
//! [`Sequence`], so one model can serve several texts.
//!
//! Follow one token through these files:
//!
//! ```text
//! model.rs         embedding -> each layer -> scores
//! attention.rs     a layer's look at earlier tokens, or
//! short_conv.rs    at the last few tokens only
//! feed_forward.rs  a layer's work on the token itself, or
//! routed.rs        the same work, done by a few chosen experts
//! ```

mod attention;
mod feed_forward;
mod model;
mod observer;
mod routed;
mod sequence;
mod short_conv;
mod weights;

pub use model::Model;
pub use observer::Observer;
pub use sequence::Sequence;
