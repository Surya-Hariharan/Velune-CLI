//! Runs a model on the processor.
//!
//! [`Model::load`] reads the weights every token needs. [`Model::advance`] feeds tokens to the
//! model and returns the scores of the next one. What the model remembers about a text is in a
//! [`Sequence`], with one active sequence per loaded model.
//!
//! Follow one token through these files:
//!
//! ```text
//! model.rs         embedding -> each layer -> scores
//! attention.rs     a layer's look at earlier tokens, or
//! short_conv.rs    at the last few tokens only
//! feed_forward.rs  a layer's work on the token itself, or
//! routed.rs        the same work, done by a few chosen experts
//! expert_cache.rs  which experts are in memory and which are read from the file
//! ```
//!
//! `graph.rs` runs the same steps entirely on a graphics card.

mod attention;
mod expert_cache;
mod feed_forward;
#[cfg(feature = "gpu")]
mod graph;
mod host_guard;
mod model;
mod observer;
mod prefetch;
mod routed;
mod sequence;
mod short_conv;
mod weights;

pub use expert_cache::ExpertStats;
#[cfg(feature = "gpu")]
pub use graph::Graph;
pub use model::Model;
pub use observer::Observer;
pub use sequence::Sequence;
