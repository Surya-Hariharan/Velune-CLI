//! Experts of one layer when only some of them fit on the graphics card.
//!
//! Each slot holds one expert. An expert that is needed and missing replaces the one that was
//! used least. Nothing is kept in the engine's own memory: the system already keeps recently read
//! parts of the file in memory nobody else needs.

use std::time::Instant;

use artifacts::{Blob, Tensor};
use contracts::{EngineError, Result};
use families::ExpertSpec;
use kernels::gpu::resident::{Buffer, Compute, Job, Step, Table, Uploader};

use super::load::{READERS, split, stream};
use crate::expert_cache::ExpertStats;
use crate::routed::{Route, choose_for_token};

/// How much of an expert's score is left one token later. Slow, because experts come back.
const KEPT: f32 = 0.95;

pub struct Slots {
    pub used: usize,
    pub scale: f32,
    pub bias: Vec<f32>,
    /// Gate, up and down of the expert in each slot.
    pub tables: [Table; 3],
    pub experts: Vec<ExpertSpec>,
    /// The expert in each slot.
    pub holds: Vec<Option<usize>>,
    /// The share of recent tokens that used each expert.
    pub scores: Vec<f32>,
    pub steps: Steps,
}

pub struct Steps {
    /// Router scores of every token, read by the host.
    pub routes: Buffer,
    pub jobs: Buffer,
    pub gated: Step,
    /// All experts of a token at once.
    pub routed: Step,
    /// One expert at a time, added up by `combine`.
    pub single: Step,
    pub combine: Step,
}

/// Experts that arrived run in groups of this size, while the drive reads the next ones.
const GROUP: usize = 4;

impl Slots {
    /// Chooses the experts from the router's `scores` and runs them. The last steps are returned,
    /// to go with the next submission.
    pub fn run<'a>(
        &'a mut self,
        gpu: &Compute,
        readers: &[Blob],
        uploader: &mut Uploader,
        scores: &[f32],
        stats: &mut ExpertStats,
    ) -> Result<Vec<(&'a Step, u32)>> {
        let started = Instant::now();
        let routes: Vec<Route> = scores
            .chunks_exact(self.experts.len())
            .map(|scores| choose_for_token(scores, &self.bias, self.used, self.scale))
            .collect();
        stats.gpu_expert_rows += (routes.len() * self.used) as u64;
        let (present, missing) = self.count(&routes);
        stats.hits += present.len() as u64;
        stats.device_hits += present.len() as u64;
        stats.choice_time += started.elapsed();

        if let [route] = routes.as_slice() {
            let mut busy = self.slots_of(&route.experts);
            self.bring(&missing, readers, uploader, stats, &mut busy, |_, _, _| {})?;
            let started = Instant::now();
            gpu.write(&self.steps.jobs, &self.jobs(&routes, &route.experts));
            stats.choice_time += started.elapsed();
            let used = self.used as u32;
            return Ok(vec![(&self.steps.gated, used), (&self.steps.routed, 1)]);
        }

        self.run_group(gpu, &routes, &present);
        // Parts of several experts arrive at once. With few slots, take fewer experts at a time.
        let most = if self.holds.len() >= 2 * READERS {
            missing.len().max(1)
        } else {
            self.holds.len()
        };
        for missing in missing.chunks(most) {
            let mut waiting = Vec::new();
            let mut busy = Vec::new();
            self.bring(
                missing,
                readers,
                uploader,
                stats,
                &mut busy,
                |slots, slot, busy| {
                    waiting.push(slot);
                    if waiting.len() == GROUP {
                        slots.run_group(gpu, &routes, &slots.held(&waiting));
                        // What is written into these slots now takes effect after the group.
                        busy.retain(|slot| !waiting.contains(slot));
                        waiting.clear();
                    }
                },
            )?;
            self.run_group(gpu, &routes, &self.held(&waiting));
        }
        Ok(vec![(&self.steps.combine, routes.len() as u32)])
    }

    fn run_group(&self, gpu: &Compute, routes: &[Route], experts: &[usize]) {
        let jobs = self.jobs(routes, experts);
        let count = jobs.len() as u32 / 4;
        if count > 0 {
            gpu.write(&self.steps.jobs, &jobs);
            gpu.submit(&[(&self.steps.gated, count), (&self.steps.single, count)]);
        }
    }

    fn slots_of(&self, experts: &[usize]) -> Vec<usize> {
        let held = |&slot: &usize| self.holds[slot].is_some_and(|e| experts.contains(&e));
        (0..self.holds.len()).filter(held).collect()
    }

    fn held(&self, slots: &[usize]) -> Vec<usize> {
        slots.iter().filter_map(|&slot| self.holds[slot]).collect()
    }

    /// Updates the scores and returns the experts in use: those with a slot, then the others.
    /// They are in the order of the file, which a drive reads faster.
    fn count(&mut self, routes: &[Route]) -> (Vec<usize>, Vec<usize>) {
        let mut uses = vec![0; self.experts.len()];
        for &expert in routes.iter().flat_map(|route| &route.experts) {
            uses[expert] += 1;
        }
        let kept = KEPT.powi(routes.len() as i32);
        for (score, &uses) in self.scores.iter_mut().zip(&uses) {
            *score = kept * *score + (1.0 - kept) * uses as f32 / routes.len() as f32;
        }
        (0..uses.len())
            .filter(|&expert| uses[expert] > 0)
            .partition(|&expert| self.holds.contains(&Some(expert)))
    }

    fn jobs(&self, routes: &[Route], wanted: &[usize]) -> Vec<u32> {
        let mut words = Vec::new();
        for (token, route) in routes.iter().enumerate() {
            for (rank, (expert, &weight)) in route.experts.iter().zip(&route.weights).enumerate() {
                if !wanted.contains(expert) {
                    continue;
                }
                let slot = self.holds.iter().position(|held| *held == Some(*expert));
                let job = Job {
                    slot: slot.expect("a wanted expert has a slot") as u32,
                    token: token as u32,
                    weight,
                    place: (token * self.used + rank) as u32,
                };
                words.extend(job.words());
            }
        }
        words
    }

    /// Reads the `missing` experts into slots that are not `busy`. Calls `arrived` with the slot
    /// of each complete expert, which stays busy until `arrived` releases it.
    fn bring(
        &mut self,
        missing: &[usize],
        readers: &[Blob],
        uploader: &mut Uploader,
        stats: &mut ExpertStats,
        busy: &mut Vec<usize>,
        mut arrived: impl FnMut(&Self, usize, &mut Vec<usize>),
    ) -> Result<()> {
        if missing.is_empty() {
            return Ok(());
        }
        let mut parts = Vec::new();
        for (index, &expert) in missing.iter().enumerate() {
            for (matrix, tensor) in tensors(&self.experts[expert]).into_iter().enumerate() {
                parts.extend(split(tensor, index * 3 + matrix)?);
            }
        }
        let mut slots: Vec<Option<usize>> = vec![None; missing.len()];
        let mut left = vec![0; missing.len()];
        for part in &parts {
            left[part.matrix / 3] += 1;
        }
        stats.misses += missing.len() as u64;
        stats.device_uploads += missing.len() as u64;
        let started = Instant::now();
        let times = stream(readers, &parts, |part, bytes| {
            let (index, matrix) = (part.matrix / 3, part.matrix % 3);
            let slot = match slots[index] {
                Some(slot) => slot,
                None => {
                    let slot = self.victim(busy)?;
                    // Empty until every part has arrived, in case a read fails.
                    stats.device_evictions += u64::from(self.holds[slot].take().is_some());
                    busy.push(slot);
                    *slots[index].insert(slot)
                }
            };
            let start = slot as u64 * tensors(&self.experts[missing[index]])[matrix].bytes;
            let uploading = Instant::now();
            uploader.fill(&self.tables[matrix], start + part.start, bytes)?;
            stats.gpu.weight_upload += uploading.elapsed();
            stats.bytes_read += bytes.len() as u64;
            left[index] -= 1;
            if left[index] == 0 {
                self.holds[slot] = Some(missing[index]);
                arrived(self, slot, busy);
            }
            Ok(())
        })?;
        stats.reader_wait += times.waited;
        stats.reader_busy += times.busy;
        stats.read_time += started.elapsed();
        Ok(())
    }

    /// An empty slot, or the one whose expert was used least.
    fn victim(&self, busy: &[usize]) -> Result<usize> {
        let score = |slot: usize| self.holds[slot].map_or(-1.0, |expert| self.scores[expert]);
        (0..self.holds.len())
            .filter(|slot| !busy.contains(slot))
            .min_by(|&a, &b| score(a).total_cmp(&score(b)))
            .ok_or_else(|| EngineError::unsupported("too few slots for the experts in use"))
    }
}

pub fn tensors(expert: &ExpertSpec) -> [&Tensor; 3] {
    [&expert.gate, &expert.up, &expert.down]
}
