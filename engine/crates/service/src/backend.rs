//! The two ways to run a model: layer by layer from the processor, or as one graph on the GPU.

use contracts::Result;
use executor::{ExpertStats, Model, Sequence};
use planner::Plan;

#[allow(clippy::large_enum_variant)] // A program has one.
pub enum Backend {
    Layers(Model),
    #[cfg(feature = "gpu")]
    Graph(executor::Graph),
}

impl Backend {
    pub fn plan(&self) -> Plan {
        match self {
            Self::Layers(model) => model.plan(),
            #[cfg(feature = "gpu")]
            Self::Graph(graph) => graph.plan(),
        }
    }

    pub fn expert_stats(&self) -> ExpertStats {
        match self {
            Self::Layers(model) => model.expert_stats(),
            #[cfg(feature = "gpu")]
            Self::Graph(graph) => graph.expert_stats(),
        }
    }

    pub fn new_sequence(&self, capacity: usize) -> Result<Sequence> {
        match self {
            Self::Layers(model) => model.new_sequence(capacity),
            #[cfg(feature = "gpu")]
            Self::Graph(graph) => graph.new_sequence(capacity),
        }
    }

    /// Gives memory back if other programs need it. For use between requests, because requests check
    /// by themselves.
    pub fn check_memory(&self) -> Result<()> {
        match self {
            Self::Layers(model) => model.check_memory(),
            #[cfg(feature = "gpu")]
            Self::Graph(graph) => graph.check_memory(),
        }
    }

    /// Marks the end of the text as the place to go back to, instead of an earlier one.
    pub fn mark(&self, sequence: &mut Sequence) -> Result<()> {
        match self {
            Self::Layers(model) => model.mark(sequence),
            #[cfg(feature = "gpu")]
            Self::Graph(graph) => graph.mark(sequence)?,
        }
        Ok(())
    }

    pub fn prefix(&self, sequence: &mut Sequence, restore: bool) -> Result<()> {
        match self {
            Self::Layers(model) => model.prefix(sequence, restore),
            #[cfg(feature = "gpu")]
            Self::Graph(graph) => graph.prefix(sequence, restore),
        }
    }

    /// Forgets everything after the mark, which stays.
    pub fn rewind(&self, sequence: &mut Sequence) -> Result<()> {
        match self {
            Self::Layers(model) => model.rewind(sequence),
            #[cfg(feature = "gpu")]
            Self::Graph(graph) => graph.rewind(sequence),
        }
    }

    pub fn advance(&self, sequence: &mut Sequence, tokens: &[u32]) -> Result<Vec<f32>> {
        match self {
            Self::Layers(model) => model.advance(sequence, tokens, &mut ()),
            #[cfg(feature = "gpu")]
            Self::Graph(graph) => graph.advance(sequence, tokens),
        }
    }
}
