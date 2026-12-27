//! The experts of one layer, where some or all of them have a slot on the graphics card.
//!
//! For several tokens, every expert in use gets a slot, one after another. An expert that is
//! missing replaces the one that was used least. The jobs are sorted by expert, because eight jobs
//! of the same expert share every read of its weights.
//!
//! For one token, the processor runs the experts without a slot while the card runs the others.
//! Moving an expert takes longer than running it once.

use std::time::Instant;

use artifacts::{Blob, Tensor};
use contracts::{EngineError, Result};
use families::ExpertSpec;
use kernels::gpu::resident::{Awake, Buffer, Compute, Job, Step, Table, Uploader, Work};
use rayon::prelude::*;

use super::load::{Part, READERS, stream_beside, stream_with, whole};
use super::store::Store;
use crate::expert_cache::{ExpertId, ExpertStats};
use crate::feed_forward;
use crate::routed::choose_for_token;

/// An expert moves to the card for the next tokens if its score is this much higher than that of
/// the expert it replaces. Otherwise two experts could take each other's place at every token.
const BETTER: f32 = 0.2;

pub struct Slots {
    pub layer: usize,
    pub scale: f32,
    pub bias: Vec<f32>,
    /// Gate, up and down of the expert in each slot.
    pub tables: [Table; 3],
    pub experts: Vec<ExpertSpec>,
    /// The expert in each slot.
    pub holds: Vec<Option<usize>>,
}

pub struct Steps {
    /// Router scores of every token, and the input of the experts. The host reads both.
    pub routes: Buffer,
    pub normed: Buffer,
    pub jobs: Buffer,
    /// Writes the jobs of one token on the device. Only if every expert has a slot, and not for
    /// every kind of router.
    pub route: Option<Step>,
    /// Experts of one token. `routed` has a step for each number of them, from one to all.
    pub gated: Step,
    pub routed: Vec<Step>,
    /// Adds what the processor wrote to `parts`.
    pub parts: Buffer,
    pub add: Step,
    /// Eight jobs of an expert at once. `combine` adds up the results of each token in `parts`.
    pub gated_many: Step,
    pub routed_many: Step,
    pub combine: Step,
}

/// Experts that arrived run in groups of this size, while the drive reads the next ones.
const GROUP: usize = 4;

impl Steps {
    /// Experts per token.
    pub fn used(&self) -> usize {
        self.routed.len()
    }

    /// Runs one token without the host, if the device can choose the experts.
    pub fn on_device(&self) -> Option<Vec<Work<'_>>> {
        let mut work = vec![(self.route.as_ref()?, 1)];
        work.extend(self.one_token(self.used()));
        Some(work)
    }

    fn one_token(&self, jobs: usize) -> Vec<Work<'_>> {
        match jobs.checked_sub(1) {
            Some(last) => vec![(&self.gated, jobs as u32), (&self.routed[last], 1)],
            None => Vec::new(),
        }
    }
}

/// What the experts of all layers share.
pub struct Shared<'a> {
    pub guard: Option<&'a super::thermal::Guard>,
    pub sequence: &'a crate::sequence::Sequence,
    pub gpu: &'a Compute,
    pub awake: &'a Awake,
    pub readers: &'a [Blob],
    pub uploader: &'a mut Uploader,
    pub store: &'a mut Store,
    pub stats: &'a mut ExpertStats,
}

impl Slots {
    /// Chooses the experts from the router's `scores` and runs them. `x` is their input if there
    /// is one token. The last steps are returned, to go with the next submission.
    pub fn run<'a>(
        &mut self,
        steps: &'a Steps,
        shared: &mut Shared,
        scores: &[f32],
        x: &[f32],
    ) -> Result<Vec<Work<'a>>> {
        let started = Instant::now();
        let tokens = scores.len() / self.experts.len();
        let uses = self.choose(scores, steps.used());
        let counts = uses.iter().map(Vec::len);
        shared.store.count(self.layer, counts, tokens);
        let used = |&expert: &usize| !uses[expert].is_empty();
        let present: Vec<usize> = (0..self.holds.len())
            .filter(|&slot| self.holds[slot].as_ref().is_some_and(used))
            .collect();
        // In the order of the file, which a drive reads faster.
        let missing: Vec<usize> = (0..uses.len())
            .filter(used)
            .filter(|&expert| !self.holds.contains(&Some(expert)))
            .collect();
        let stats = &mut *shared.stats;
        stats.hits += present.len() as u64;
        stats.device_hits += present.len() as u64;
        stats.choice_time += started.elapsed();
        if tokens == 1 {
            self.run_token(steps, shared, &uses, &present, &missing, x)
        } else {
            self.run_prompt(steps, shared, &uses, &present, &missing)?;
            Ok(vec![(&steps.combine, tokens as u32)])
        }
    }

    fn run_token<'a>(
        &mut self,
        steps: &'a Steps,
        shared: &mut Shared,
        uses: &[Vec<Job>],
        present: &[usize],
        missing: &[usize],
        x: &[f32],
    ) -> Result<Vec<Work<'a>>> {
        let jobs = present.iter().flat_map(|&slot| self.jobs(slot, uses));
        let mut jobs: Vec<Job> = jobs.collect();
        jobs.sort_unstable_by_key(|job| job.place);
        let words: Vec<u32> = jobs.iter().flat_map(|job| job.words()).collect();
        shared.gpu.write(&steps.jobs, &words);
        shared.stats.gpu_expert_rows += jobs.len() as u64;
        let on_card = steps.one_token(jobs.len());
        if missing.is_empty() {
            return Ok(on_card);
        }
        if !on_card.is_empty() {
            shared.gpu.submit(&on_card);
        }

        // Keep reduction order independent of matrix arrival order.
        let mut results = vec![None; missing.len()];
        self.read(missing, shared, x, &mut results)?;
        let started = Instant::now();
        let store = &*shared.store;
        if results.iter().any(Option::is_none) {
            results
                .par_iter_mut()
                .zip(missing)
                .for_each(|(result, &expert)| {
                    result.get_or_insert_with(|| {
                        let matrices = store.get((self.layer, expert)).expect("read above");
                        feed_forward::run(matrices, x)
                    });
                });
        }
        let mut sum = vec![0.0; x.len()];
        for (&expert, result) in missing.iter().zip(&results) {
            let result = result.as_ref().expect("completed expert");
            let weight = uses[expert][0].weight;
            for (sum, value) in sum.iter_mut().zip(result) {
                *sum += weight * value;
            }
        }
        shared.gpu.write(&steps.parts, &sum);
        shared.stats.cpu_expert_time += started.elapsed();
        shared.stats.cpu_expert_rows += missing.len() as u64;

        // The card has its jobs of this token, so any slot may change now.
        for &expert in missing {
            let id = (self.layer, expert);
            let (slot, score) = self.least_used(shared.store, &[])?;
            if shared.store.score(id) > score + BETTER {
                self.move_to(slot, expert, shared)?;
                shared.store.remove(id);
            }
        }
        Ok(vec![(&steps.add, 1)])
    }

    /// Reads the `missing` experts of one token into the store, if they are not there.
    fn read(
        &self,
        missing: &[usize],
        shared: &mut Shared,
        x: &[f32],
        results: &mut [Option<Vec<f32>>],
    ) -> Result<()> {
        let needed: Vec<ExpertId> = missing.iter().map(|&expert| (self.layer, expert)).collect();
        let absent = self.absent(missing, shared);
        if absent.is_empty() {
            return Ok(());
        }
        let mut buffers = Vec::with_capacity(absent.len() * 3);
        for &expert in &absent {
            let id = (self.layer, expert);
            let reuse = shared
                .store
                .admit_token(id, &self.experts[expert], &needed)
                .ok_or_else(|| EngineError::unsupported("too little memory for one token"))?;
            shared.stats.reused_bytes +=
                reuse.iter().flatten().map(|b| b.len() as u64).sum::<u64>();
            buffers.extend(reuse.map(std::sync::Mutex::new));
        }
        let parts = self.parts(&absent);
        let mut pending = parts.len();
        let reads = shared.awake.during(|| {
            // A nested Rayon matrix operation may need the reader threads.
            // Every part already has space reserved by admit_token. Let all
            // readers finish without waiting on the consumer.
            stream_with(
                shared.readers,
                &parts,
                parts.len(),
                |part| {
                    buffers[part.matrix]
                        .lock()
                        .expect("one reader per part")
                        .take()
                },
                |next| {
                    let Some((part, bytes)) = next else {
                        if pending > 0 {
                            for (&expert, result) in missing.iter().zip(results.iter_mut()) {
                                if result.is_none()
                                    && let Some(matrices) = shared.store.get((self.layer, expert))
                                {
                                    let started = Instant::now();
                                    *result = Some(feed_forward::run(matrices, x));
                                    shared.stats.cpu_expert_time += started.elapsed();
                                    return Ok(true);
                                }
                            }
                        }
                        return Ok(false);
                    };
                    pending -= 1;
                    let (expert, matrix) = (absent[part.matrix / 3], part.matrix % 3);
                    let tensor = tensors(&self.experts[expert])[matrix];
                    shared
                        .store
                        .fill((self.layer, expert), matrix, tensor, bytes)?;
                    Ok(true)
                },
            )
        })?;
        shared.stats.add_reads(&reads);
        Ok(())
    }

    /// The experts that must come from the drive. The others count as found.
    fn absent(&self, missing: &[usize], shared: &mut Shared) -> Vec<usize> {
        let mut absent = missing.to_vec();
        absent.retain(|&expert| shared.store.get((self.layer, expert)).is_none());
        shared.stats.hits += (missing.len() - absent.len()) as u64;
        shared.stats.misses += absent.len() as u64;
        absent
    }

    fn parts(&self, experts: &[usize]) -> Vec<Part> {
        let experts = experts.iter().enumerate();
        experts
            .flat_map(|(index, &expert)| whole(&self.experts[expert], index))
            .collect()
    }

    fn run_prompt(
        &mut self,
        steps: &Steps,
        shared: &mut Shared,
        uses: &[Vec<Job>],
        present: &[usize],
        missing: &[usize],
    ) -> Result<()> {
        shared.stats.gpu_expert_rows += uses.iter().map(Vec::len).sum::<usize>() as u64;
        if let Some(guard) = shared.guard {
            guard.pace(shared.gpu, shared.stats.gpu.weight_upload, shared.sequence)?;
        }
        self.run_group(shared.gpu, steps, uses, present);
        // Parts of several experts arrive at once. With few slots, take fewer experts at a time.
        let most = if self.holds.len() >= 2 * READERS {
            missing.len().max(1)
        } else {
            self.holds.len()
        };
        for missing in missing.chunks(most) {
            // Slots that are being filled, and those of them that are complete. What is written
            // into a slot after its group was submitted takes effect after the group.
            let (mut busy, mut waiting) = (Vec::new(), Vec::new());
            let absent = self.absent(missing, shared);
            // Those in the store move to the card whenever the drive has nothing ready.
            let mut stored = missing.to_vec();
            stored.retain(|expert| !absent.contains(expert));
            let stored_ids: Vec<ExpertId> = stored.iter().map(|&e| (self.layer, e)).collect();
            let mut stored = stored.into_iter();
            let mut slots = vec![None; absent.len()];
            let mut left = vec![3; absent.len()];
            let readers = shared.readers;
            let reads = stream_beside(readers, &self.parts(&absent), |next| {
                // Readers use a bounded channel. A cooling pause cannot accumulate
                // an unbounded queue of uploads, and an error drops the receiver.
                if let Some(guard) = shared.guard {
                    guard.pace(shared.gpu, shared.stats.gpu.weight_upload, shared.sequence)?;
                }
                let slot = if let Some((part, bytes)) = next {
                    let (index, matrix) = (part.matrix / 3, part.matrix % 3);
                    let expert = absent[index];
                    let id = (self.layer, expert);
                    let slot = match slots[index] {
                        Some(slot) => slot,
                        None => {
                            let (slot, _) = self.least_used(shared.store, &busy)?;
                            // Empty until every part has arrived, in case a read fails.
                            self.empty(slot, shared.stats);
                            busy.push(slot);
                            let (spec, score) = (&self.experts[expert], shared.store.score(id));
                            shared.store.admit(id, spec, score, &stored_ids);
                            *slots[index].insert(slot)
                        }
                    };
                    self.upload([slot, matrix], &bytes, shared.uploader, shared.stats)?;
                    let tensor = tensors(&self.experts[expert])[matrix];
                    shared.store.fill(id, matrix, tensor, bytes)?;
                    left[index] -= 1;
                    if left[index] > 0 {
                        return Ok(true);
                    }
                    self.holds[slot] = Some(expert);
                    slot
                } else {
                    let Some(expert) = stored.next() else {
                        return Ok(false);
                    };
                    let (slot, _) = self.least_used(shared.store, &busy)?;
                    self.move_to(slot, expert, shared)?;
                    busy.push(slot);
                    slot
                };
                waiting.push(slot);
                if waiting.len() == GROUP {
                    self.run_group(shared.gpu, steps, uses, &waiting);
                    busy.retain(|slot| !waiting.contains(slot));
                    waiting.clear();
                }
                Ok(true)
            })?;
            shared.stats.add_reads(&reads);
            self.run_group(shared.gpu, steps, uses, &waiting);
        }
        // Those that kept a slot are not needed twice.
        for expert in self.holds.iter().flatten() {
            shared.store.remove((self.layer, *expert));
        }
        Ok(())
    }

    /// The jobs of each expert. Their slots are not known yet.
    fn choose(&self, scores: &[f32], used: usize) -> Vec<Vec<Job>> {
        let mut uses = vec![Vec::new(); self.experts.len()];
        for (token, scores) in scores.chunks_exact(self.experts.len()).enumerate() {
            let route = choose_for_token(scores, &self.bias, used, self.scale);
            for (rank, (&expert, &weight)) in route.experts.iter().zip(&route.weights).enumerate() {
                uses[expert].push(Job {
                    slot: 0,
                    token: token as u32,
                    weight,
                    place: (token * used + rank) as u32,
                });
            }
        }
        uses
    }

    /// The jobs of the expert in `slot`.
    fn jobs(&self, slot: usize, uses: &[Vec<Job>]) -> impl Iterator<Item = Job> {
        let jobs = self.holds[slot].map_or(&[][..], |expert| &uses[expert]);
        let slot = slot as u32;
        jobs.iter().map(move |job| Job { slot, ..*job })
    }

    fn run_group(&self, gpu: &Compute, steps: &Steps, uses: &[Vec<Job>], slots: &[usize]) {
        let mut words = Vec::new();
        for &slot in slots {
            let jobs: Vec<Job> = self.jobs(slot, uses).collect();
            // The last job fills up its eight. It writes the same result again.
            let last = jobs.last().copied();
            let all = jobs
                .iter()
                .copied()
                .chain(std::iter::repeat_n(last, 7).flatten());
            words.extend(
                all.take(jobs.len().next_multiple_of(8))
                    .flat_map(Job::words),
            );
        }
        for words in words.chunks(steps.jobs.size() as usize / 4) {
            let count = words.len() as u32 / 4;
            gpu.write(&steps.jobs, words);
            gpu.submit(&[(&steps.gated_many, count), (&steps.routed_many, count)]);
        }
    }

    /// The slot that is empty or whose expert was used least, and the score of that expert.
    fn least_used(&self, store: &Store, busy: &[usize]) -> Result<(usize, f32)> {
        let score = |expert: Option<usize>| expert.map_or(-1.0, |e| store.score((self.layer, e)));
        let slots = self.holds.iter().map(|&expert| score(expert)).enumerate();
        slots
            .filter(|(slot, _)| !busy.contains(slot))
            .min_by(|(_, a), (_, b)| a.total_cmp(b))
            .ok_or_else(|| EngineError::unsupported("too few slots for the experts in use"))
    }

    /// Moves an expert from the store into the slot.
    fn move_to(&mut self, slot: usize, expert: usize, shared: &mut Shared) -> Result<()> {
        self.empty(slot, shared.stats);
        let matrices = shared
            .store
            .get((self.layer, expert))
            .expect("found before");
        for (index, matrix) in matrices.into_iter().enumerate() {
            self.upload(
                [slot, index],
                matrix.packed(),
                shared.uploader,
                shared.stats,
            )?;
        }
        self.holds[slot] = Some(expert);
        Ok(())
    }

    fn empty(&mut self, slot: usize, stats: &mut ExpertStats) {
        stats.device_evictions += u64::from(self.holds[slot].take().is_some());
        stats.device_uploads += 1;
    }

    fn upload(
        &self,
        [slot, matrix]: [usize; 2],
        bytes: &[u8],
        uploader: &mut Uploader,
        stats: &mut ExpertStats,
    ) -> Result<()> {
        let started = Instant::now();
        uploader.fill(&self.tables[matrix], (slot * bytes.len()) as u64, bytes)?;
        stats.gpu.weight_upload += started.elapsed();
        Ok(())
    }
}

pub fn tensors(expert: &ExpertSpec) -> [&Tensor; 3] {
    [&expert.gate, &expert.up, &expert.down]
}
