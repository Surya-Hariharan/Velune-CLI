//! Experts in the computer's memory, for those without a slot on the graphics card.
//!
//! The processor runs them from here, and a prompt takes them from here instead of the drive. All
//! layers share one limit in bytes. When it is reached, the experts that were used least go first.

use std::collections::HashMap;
use std::time::{Duration, Instant};

use artifacts::Tensor;
use contracts::Result;
use families::ExpertSpec;
use kernels::Matrix;
use planner::{Limits, Memory};

use crate::expert_cache::{ExpertId, expert_bytes};
use crate::weights::matrix;

/// How much of an expert's score is left one token later. Slow, because experts come back.
const KEPT: f32 = 0.95;
/// A check takes about 10 ms.
const TIME_BETWEEN_CHECKS: Duration = Duration::from_secs(1);

pub struct Store {
    /// The share of recent tokens that used each expert of each layer.
    scores: Vec<Vec<f32>>,
    experts: HashMap<ExpertId, Entry>,
    bytes: u64,
    /// The most bytes the store may hold now, and by the plan.
    limit: u64,
    planned: u64,
    /// The store always has room for the experts of one token in one layer.
    least: u64,
    /// What must stay free besides the store.
    spare: u64,
    limits: Limits,
    checked: Instant,
    pub peak: u64,
    pub evictions: u64,
}

struct Entry {
    /// Gate, up and down, as far as they have arrived.
    parts: [Option<Matrix>; 3],
    bytes: u64,
}

impl Store {
    /// `experts` has the number of experts in each layer.
    pub fn new(experts: &[usize], [planned, least, spare]: [u64; 3], limits: Limits) -> Self {
        Self {
            scores: experts.iter().map(|&count| vec![0.0; count]).collect(),
            experts: HashMap::new(),
            bytes: 0,
            limit: planned,
            planned,
            least,
            spare,
            limits,
            checked: Instant::now(),
            peak: 0,
            evictions: 0,
        }
    }

    pub fn bytes(&self) -> u64 {
        self.bytes
    }

    pub fn limit(&self) -> u64 {
        self.limit
    }

    pub fn score(&self, (layer, expert): ExpertId) -> f32 {
        self.scores[layer][expert]
    }

    /// Updates the scores of a layer. `uses` has the number of `tokens` that use each expert.
    pub fn count(&mut self, layer: usize, uses: impl Iterator<Item = usize>, tokens: usize) {
        let kept = KEPT.powi(tokens as i32);
        for (score, uses) in self.scores[layer].iter_mut().zip(uses) {
            *score = kept * *score + (1.0 - kept) * uses as f32 / tokens as f32;
        }
    }

    /// Gate, up and down of an expert that is here.
    pub fn get(&self, id: ExpertId) -> Option<[&Matrix; 3]> {
        let [gate, up, down] = &self.experts.get(&id)?.parts;
        Some([gate.as_ref()?, up.as_ref()?, down.as_ref()?])
    }

    /// Makes room for an expert that is about to be read. Experts with a lower score than `score`
    /// leave for it, but none of `needed`. Returns whether there is room.
    pub fn admit(
        &mut self,
        id: ExpertId,
        spec: &ExpertSpec,
        score: f32,
        needed: &[ExpertId],
    ) -> bool {
        self.remove(id);
        let bytes = expert_bytes(spec);
        while self.bytes + bytes > self.limit {
            let least = self.least_used(needed);
            match least.filter(|&least| self.score(least) < score) {
                Some(least) => self.evict(least),
                None => return false,
            }
        }
        let parts = [None, None, None];
        self.experts.insert(id, Entry { parts, bytes });
        self.bytes += bytes;
        self.peak = self.peak.max(self.bytes);
        true
    }

    /// Takes one of the three matrices of an admitted expert.
    pub fn fill(
        &mut self,
        id: ExpertId,
        part: usize,
        tensor: &Tensor,
        packed: Vec<u8>,
    ) -> Result<()> {
        if let Some(entry) = self.experts.get_mut(&id) {
            entry.parts[part] = Some(matrix(tensor, packed)?);
        }
        Ok(())
    }

    pub fn remove(&mut self, id: ExpertId) {
        if let Some(entry) = self.experts.remove(&id) {
            self.bytes -= entry.bytes;
        }
    }

    /// Keeps to the limits while other programs take and release memory.
    pub fn check_memory(&mut self) -> Result<()> {
        if self.checked.elapsed() < TIME_BETWEEN_CHECKS {
            return Ok(());
        }
        self.checked = Instant::now();
        let memory = Memory::measure()?;
        memory.check_floor()?;
        if self.planned == 0 {
            return Ok(());
        }
        let headroom = memory.headroom(&self.limits)? - i128::from(self.spare);
        let room = (i128::from(self.bytes) + headroom).max(0) as u64;
        self.limit = room.max(self.least).min(self.planned);
        while self.bytes > self.limit {
            let least = self.least_used(&[]).expect("it holds bytes");
            self.evict(least);
        }
        Ok(())
    }

    fn evict(&mut self, id: ExpertId) {
        self.remove(id);
        self.evictions += 1;
    }

    fn least_used(&self, needed: &[ExpertId]) -> Option<ExpertId> {
        let ids = self.experts.keys().filter(|id| !needed.contains(id));
        ids.min_by(|a, b| self.score(**a).total_cmp(&self.score(**b)).then(a.cmp(b)))
            .copied()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A store with room for two experts of the small model's layer 2, and those experts.
    fn store() -> (Store, Vec<ExpertSpec>, artifacts::ModelFile) {
        let file = artifacts::ModelFile::open(&fixtures::tiny_model()).unwrap();
        let model = families::read_model(&file).unwrap();
        let experts = super::super::experts(&model.layers[2].feed_forward).to_vec();
        let size = expert_bytes(&experts[0]);
        let limits = Limits {
            reserve_percent: Some(0),
            most: None,
        };
        let mut store = Store::new(&[experts.len()], [2 * size, size, 0], limits);
        store.count(0, 0..experts.len(), experts.len());
        (store, experts, file)
    }

    fn fill(store: &mut Store, expert: usize, spec: &ExpertSpec, file: &artifacts::ModelFile) {
        for (part, tensor) in [&spec.gate, &spec.up, &spec.down].into_iter().enumerate() {
            assert!(store.get((0, expert)).is_none());
            let mut packed = vec![0; tensor.bytes as usize];
            file.blob.read_exact_at(&mut packed, tensor.offset).unwrap();
            store.fill((0, expert), part, tensor, packed).unwrap();
        }
        assert!(store.get((0, expert)).is_some());
    }

    #[test]
    fn the_least_used_expert_makes_room() {
        // A higher number was used more often.
        let (mut store, experts, file) = store();
        let score = |store: &Store, expert| store.score((0, expert));
        for expert in [2, 1] {
            let score = score(&store, expert);
            assert!(store.admit((0, expert), &experts[expert], score, &[]));
            fill(&mut store, expert, &experts[expert], &file);
        }
        let full = store.bytes();
        assert_eq!(full, store.limit());

        // One that is used less stays out, unless a token needs it now.
        let zero = score(&store, 0);
        assert!(!store.admit((0, 0), &experts[0], zero, &[]));
        assert!(store.admit((0, 0), &experts[0], f32::INFINITY, &[(0, 1)]));
        assert!(store.get((0, 2)).is_none() && store.get((0, 1)).is_some());
        let three = score(&store, 3);
        assert!(store.admit((0, 3), &experts[3], three, &[]));
        assert!(store.get((0, 1)).is_some());
        assert_eq!(
            (store.bytes(), store.peak, store.evictions),
            (full, full, 2)
        );

        store.remove((0, 1));
        store.remove((0, 3));
        assert_eq!(store.bytes(), 0);
    }

    #[test]
    fn a_full_computer_leaves_only_the_least() {
        let (mut store, experts, file) = store();
        for expert in [1, 2] {
            assert!(store.admit((0, expert), &experts[expert], 1.0, &[]));
            fill(&mut store, expert, &experts[expert], &file);
        }
        store.check_memory().unwrap();
        assert_eq!(store.bytes(), 2 * store.least);
        // This program already uses more than one byte.
        store.limits.most = Some(1);
        store.checked -= TIME_BETWEEN_CHECKS;
        store.check_memory().unwrap();
        assert_eq!((store.bytes(), store.limit()), (store.least, store.least));
        assert!(store.get((0, 2)).is_some());
        // When there is room again, it may fill up again.
        store.limits.most = None;
        store.checked -= TIME_BETWEEN_CHECKS;
        store.check_memory().unwrap();
        assert_eq!(store.limit(), store.planned);
    }
}
