//! Keeps recently used experts in memory, never more than a fixed number of bytes.
//!
//! A mixture-of-experts model uses only a few experts for each token. The rest can stay in the
//! model file. When the cache is full, recent use and a bounded frequency bonus decide what makes
//! room. That happens before the new one is read, so the limit holds at every moment.
//!
//! The size of the cache changes the speed, never the result.

use std::collections::{HashMap, VecDeque};
use std::time::{Duration, Instant};

use artifacts::Blob;
use contracts::{EngineError, ErrorCode, Result};
use families::ExpertSpec;
use planner::{Limits, Memory};

use crate::feed_forward::Dense;

/// An expert's layer and its number in that layer.
pub type ExpertId = (usize, usize);

pub struct ExpertCache {
    // Pending jobs occupy the first slots, ordered by their next consumer.
    readers: VecDeque<crate::prefetch::Reader>,
    pending: VecDeque<(ExpertId, u64)>,
    depth: usize,
    limit: u64,
    ceiling: u64,
    healthy_samples: u8,
    limits: Limits,
    largest: u64,
    next_check: Instant,
    used: u64,
    entries: HashMap<ExpertId, Entry>,
    /// Counts lookups. It orders the entries by their last use.
    clock: u64,
    stats: ExpertStats,
}

struct Entry {
    expert: Dense,
    bytes: u64,
    last_used: u64,
    reuse: u8,
}

/// What the cache has done since the model was loaded.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct ExpertStats {
    /// Times an expert was already in memory.
    pub hits: u64,
    /// Times an expert was read from the file.
    pub misses: u64,
    pub bytes_read: u64,
    pub read_time: Duration,
    /// Parts of a step on the graph: reading embeddings, and choosing experts and their slots.
    pub embed_time: Duration,
    pub choice_time: Duration,
    /// Part of `read_time` in which the graph waited for its readers.
    pub reader_wait: Duration,
    /// Time inside read calls, added up over all readers.
    pub reader_busy: Duration,
    pub prefetch_wait: Duration,
    pub prefetch_reads: u64,
    pub prefetch_failures: u64,
    pub prefetch_peak: usize,
    pub prefetch_discards: u64,
    pub evictions: u64,
    /// The most bytes the cache ever held.
    pub peak_bytes: u64,
    pub pressure_trims: u64,
    pub pressure_recoveries: u64,
    pub resident_bytes: u64,
    pub limit_bytes: u64,
    pub gpu: kernels::GpuStats,
    pub cpu_expert_time: Duration,
    pub cpu_expert_rows: u64,
    pub reused_bytes: u64,
    pub gpu_expert_rows: u64,
    pub device_source: Option<&'static str>,
    pub device_plan: planner::DevicePlan,
    pub device_free: Option<u64>,
    pub device_free_low: Option<u64>,
    pub device_bytes: u64,
    pub device_buffers: u64,
    pub peak_gpu_c: Option<u32>,
    pub load_holds: u64,
    pub load_hold_time: Duration,
    pub cooling_holds: u64,
    pub cooling_time: Duration,
    pub pacing_time: Duration,
    pub device_hits: u64,
    pub device_uploads: u64,
    pub device_evictions: u64,
    pub device_submissions: u64,
    pub device_slots: usize,
    pub device_budget: u64,
}

#[cfg(feature = "gpu")]
impl ExpertStats {
    pub(crate) fn add_reads(&mut self, reads: &crate::graph::Reads) {
        self.bytes_read += reads.bytes;
        self.read_time += reads.time;
        self.reader_wait += reads.waited;
        self.reader_busy += reads.busy;
    }
}

impl ExpertCache {
    /// `largest` is the size of the largest expert. A cache that cannot hold it would never work.
    pub fn new(limit: u64, largest: u64, limits: Limits) -> Result<Self> {
        if limit < largest {
            return Err(EngineError::new(
                ErrorCode::DoesNotFit,
                format!("{limit} bytes for experts, but one expert needs {largest}"),
            ));
        }
        Ok(Self {
            readers: VecDeque::new(),
            pending: VecDeque::new(),
            depth: 1,
            limit,
            ceiling: limit,
            healthy_samples: 0,
            limits,
            largest,
            next_check: Instant::now(),
            used: 0,
            entries: HashMap::new(),
            clock: 0,
            stats: ExpertStats::default(),
        })
    }

    pub fn stats(&self) -> ExpertStats {
        ExpertStats {
            resident_bytes: self.used,
            limit_bytes: self.limit,
            ..self.stats
        }
    }

    pub fn set_prefetch_depth(&mut self, depth: usize) -> Result<()> {
        if depth > 4 {
            return Err(EngineError::invalid_request(
                "read-ahead supports at most four readers",
            ));
        }
        self.drain_reads();
        self.readers.truncate(depth);
        self.depth = depth;
        Ok(())
    }

    // The router supplies unique jobs in exact consumption order. Stop at the
    // first hit, so a speculative read never jumps ahead of a nearer miss.
    fn schedule<'a>(
        &mut self,
        current: ExpertId,
        next: impl Iterator<Item = (ExpertId, &'a ExpertSpec)>,
        blob: &Blob,
    ) {
        let mut reserved = self.entries.get(&current).map_or(0, |entry| entry.bytes);
        for (index, (id, spec)) in next.take(self.depth).enumerate() {
            if let Some(&(queued, bytes)) = self.pending.get(index) {
                debug_assert_eq!(queued, id);
                reserved += bytes;
                continue;
            }
            let bytes = expert_bytes(spec);
            if self.entries.contains_key(&id) || bytes > self.limit.saturating_sub(reserved) {
                break;
            }
            if index == self.readers.len() {
                let Ok(reader) = crate::prefetch::Reader::start() else {
                    self.depth = index;
                    break;
                };
                self.readers.push_back(reader);
            }
            self.trim_except(self.limit - bytes, Some(current));
            self.used += bytes;
            if !self.readers[index].submit(blob, spec) {
                self.used -= bytes;
                self.depth = index;
                self.readers.truncate(index);
                break;
            }
            reserved += bytes;
            self.pending.push_back((id, bytes));
            self.stats.prefetch_peak = self.stats.prefetch_peak.max(self.pending.len());
            self.stats.peak_bytes = self.stats.peak_bytes.max(self.used);
        }
    }

    fn finish_read(&mut self) {
        let (id, bytes) = self.pending.pop_front().expect("pending read");
        let started = Instant::now();
        let result = self.readers[0].finish();
        self.readers.rotate_left(1);
        self.stats.prefetch_wait += started.elapsed();
        self.used -= bytes;
        match result {
            Ok((expert, elapsed)) => {
                self.stats.read_time += elapsed;
                self.stats.prefetch_reads += 1;
                self.insert(id, expert, bytes);
            }
            // Demand retries the read and reports any persistent file error.
            Err(_) => self.stats.prefetch_failures += 1,
        }
    }

    fn drain_reads(&mut self) {
        while !self.pending.is_empty() {
            self.finish_read();
        }
    }

    /// Runs an expert and reads ahead the ones that come next.
    pub fn execute<'a>(
        &mut self,
        id: ExpertId,
        spec: &ExpertSpec,
        blob: &Blob,
        gather: impl FnOnce() -> Vec<f32>,
        next: impl Iterator<Item = (ExpertId, &'a ExpertSpec)>,
    ) -> Result<Vec<f32>> {
        if self
            .pending
            .front()
            .is_some_and(|&(queued, _)| queued == id)
        {
            self.finish_read();
        }
        self.get(id, spec, blob)?;
        self.schedule(id, next, blob);
        let inputs = gather();
        let started = Instant::now();
        let result = self.entries[&id].expert.forward(&inputs);
        self.stats.cpu_expert_time += started.elapsed();
        self.stats.cpu_expert_rows += (inputs.len() / spec.gate.dims[0] as usize) as u64;
        Ok(result)
    }

    /// Measure at layer and expert boundaries, never while an expert is borrowed.
    pub fn check_pressure(&mut self) -> Result<()> {
        if Instant::now() < self.next_check {
            return Ok(());
        }
        // Convert all reservations to evictable entries before measuring.
        self.drain_reads();
        self.reclaim(|| {
            let memory = Memory::measure()?;
            memory.check_floor()?;
            Ok(memory)
        })?;
        self.next_check = Instant::now() + Duration::from_millis(250);
        Ok(())
    }

    fn reclaim(&mut self, mut measure: impl FnMut() -> Result<Memory>) -> Result<()> {
        let mut headroom = measure()?.headroom(&self.limits)?;
        let room = (i128::from(self.used) + headroom).clamp(0, i128::from(u64::MAX)) as u64;
        if room >= self.limit {
            // Require a full second of healthy samples and leave spare room for
            // transient allocations. Changing the limit does not preload weights.
            let spare = room.saturating_sub(self.limit).saturating_sub(32 << 20);
            if self.limit < self.ceiling && spare >= self.largest.max(1) {
                self.healthy_samples += 1;
                if self.healthy_samples == 4 {
                    let increase = spare.min(self.largest.max(64 << 20));
                    self.limit = self.ceiling.min(self.limit.saturating_add(increase));
                    self.stats.pressure_recoveries += 1;
                    self.healthy_samples = 0;
                }
            } else {
                self.healthy_samples = 0;
            }
            return Ok(());
        }
        self.healthy_samples = 0;
        self.limit = room.max(self.largest);
        self.stats.pressure_trims += 1;
        // OS accounting can lag eviction. Every pass must free an entry. On the
        // last pass release all remaining weights before deciding we cannot fit.
        for attempt in 0..8 {
            if headroom >= 0 || self.used == 0 {
                break;
            }
            let deficit = (-headroom) as u64;
            let cushion = if attempt == 0 {
                0
            } else {
                deficit.min(self.largest)
            };
            let target = if attempt == 7 {
                0
            } else {
                self.used.saturating_sub(deficit).saturating_sub(cushion)
            };
            self.trim_to(target);
            self.limit = self.limit.min(self.used.max(self.largest));
            headroom = measure()?.headroom(&self.limits)?;
        }
        if headroom < i128::from(self.largest.saturating_sub(self.used)) {
            return Err(EngineError::new(
                ErrorCode::DoesNotFit,
                "memory pressure persists after releasing cached experts",
            ));
        }
        Ok(())
    }

    /// The expert, read from the file if it is not in memory.
    ///
    /// The exclusive borrow prevents eviction while a caller is using the expert.
    pub fn get(&mut self, id: ExpertId, spec: &ExpertSpec, blob: &Blob) -> Result<&Dense> {
        self.check_pressure()?;
        self.clock += 1;
        if self.entries.contains_key(&id) {
            let entry = self.entries.get_mut(&id).unwrap();
            if entry.last_used == 0 {
                self.stats.misses += 1;
            } else {
                self.stats.hits += 1;
                entry.reuse = (entry.reuse + 1).min(4);
            }
            entry.last_used = self.clock;
            return Ok(&entry.expert);
        }

        // A failed speculative read gets a synchronous retry. Settle other
        // reservations first, including on an error path out of this layer.
        self.drain_reads();
        let bytes = expert_bytes(spec);
        self.trim_to(self.limit - bytes);
        let started = Instant::now();
        let expert = Dense::load(blob, spec)?;
        self.stats.read_time += started.elapsed();
        self.stats.misses += 1;
        self.insert(id, expert, bytes);
        self.entries.get_mut(&id).unwrap().last_used = self.clock;
        Ok(&self.entries[&id].expert)
    }

    fn insert(&mut self, id: ExpertId, expert: Dense, bytes: u64) {
        self.stats.bytes_read += bytes;

        self.used += bytes;
        self.stats.peak_bytes = self.stats.peak_bytes.max(self.used);
        let entry = Entry {
            expert,
            bytes,
            last_used: 0,
            reuse: 0,
        };
        self.entries.insert(id, entry);
    }

    fn trim_to(&mut self, target: u64) {
        self.trim_except(target, None)
    }

    fn trim_except(&mut self, target: u64, pinned: Option<ExpertId>) {
        while self.used > target {
            // Reuse earns at most one cache traversal of extra lifetime.
            // Cold entries eventually displace even a previously popular route.
            let window = self.entries.len() as u64;
            let oldest = self
                .entries
                .iter()
                .filter(|(id, _)| Some(**id) != pinned)
                .min_by_key(|(id, entry)| {
                    let credit = window * u64::from(entry.reuse) / 4;
                    // Unconsumed entries remain evictable under pressure.
                    (
                        entry.last_used == 0,
                        entry.last_used.saturating_add(credit),
                        entry.last_used,
                        **id,
                    )
                });
            let (&id, _) = oldest.expect("nonzero cache usage requires an entry");
            if let Some(entry) = self.entries.remove(&id) {
                self.used -= entry.bytes;
                self.stats.evictions += 1;
                if entry.last_used == 0 {
                    self.stats.prefetch_discards += 1;
                }
            }
        }
    }
}

pub fn expert_bytes(spec: &ExpertSpec) -> u64 {
    spec.gate.bytes + spec.up.bytes + spec.down.bytes
}

#[cfg(test)]
mod tests {
    use super::*;
    use families::FeedForward;

    fn loaded(count: usize) -> (ExpertCache, u64) {
        let file = artifacts::ModelFile::open(&fixtures::tiny_model()).unwrap();
        let model = families::read_model(&file).unwrap();
        let FeedForward::Routed(layer) = &model.layers[2].feed_forward else {
            panic!()
        };
        let size = expert_bytes(&layer.experts[0]);
        let mut cache = ExpertCache::new(
            count as u64 * size,
            size,
            Limits {
                reserve_percent: Some(10),
                most: None,
            },
        )
        .unwrap();
        cache.next_check = Instant::now() + Duration::from_secs(60);
        for i in 0..count {
            cache.get((2, i), &layer.experts[0], &file.blob).unwrap();
        }
        (cache, size)
    }

    #[test]
    fn failed_read_returns_its_credit_and_allows_demand_retry() {
        let (mut cache, size) = loaded(3);
        let file = artifacts::ModelFile::open(&fixtures::tiny_model()).unwrap();
        let model = families::read_model(&file).unwrap();
        let FeedForward::Routed(layer) = &model.layers[2].feed_forward else {
            panic!()
        };
        let mut invalid = layer.experts[3].clone();
        invalid.gate.offset = 1 << 60;
        cache.set_prefetch_depth(4).unwrap();
        cache.schedule(
            (2, 0),
            [((2, 3), &invalid), ((2, 4), &layer.experts[4])].into_iter(),
            &file.blob,
        );
        assert_eq!(cache.pending.len(), 2);
        assert_eq!(cache.used, 3 * size);
        cache.finish_read();
        assert_eq!(cache.used, 2 * size);
        assert_eq!(cache.stats.prefetch_failures, 1);
        cache.get((2, 3), &layer.experts[3], &file.blob).unwrap();
        assert!(cache.pending.is_empty());
        assert!(cache.entries.contains_key(&(2, 4)));
        assert_eq!(cache.used, 3 * size);
        cache.trim_to(0);
        assert_eq!(cache.used, 0);
    }

    #[test]
    fn frequently_used_entries_get_bounded_protection() {
        let (mut cache, size) = loaded(4);
        cache.entries.get_mut(&(2, 0)).unwrap().reuse = 4;
        cache.trim_to(3 * size);
        assert!(!cache.entries.contains_key(&(2, 1)));
        assert!(cache.entries.contains_key(&(2, 0)));
        cache.entries.get_mut(&(2, 2)).unwrap().last_used = 12;
        cache.entries.get_mut(&(2, 3)).unwrap().last_used = 13;
        cache.trim_to(2 * size);
        assert!(!cache.entries.contains_key(&(2, 0)));
    }

    #[test]
    fn pressure_can_discard_an_unconsumed_read_without_counting_an_extra_lookup() {
        let (mut cache, size) = loaded(2);
        cache.entries.get_mut(&(2, 1)).unwrap().last_used = 0;
        let before = cache.stats().misses;
        cache.trim_to(size);
        assert!(cache.entries.contains_key(&(2, 1)));
        cache.trim_to(0);
        assert_eq!(cache.stats().prefetch_discards, 1);
        assert_eq!(cache.stats().misses, before);
    }

    fn sample(free: u64) -> Result<Memory> {
        Ok(Memory {
            // Preserve the simulated distance from the 10% threshold above the RAM floor.
            total: (32 << 30) + 1_000_000,
            free: (32u64 << 30) / 10 + free,
            used_by_engine: 500_000,
        })
    }

    #[test]
    fn second_sample_one_byte_short_releases_another_expert() {
        let (mut cache, size) = loaded(3);
        let mut readings = [100_000 - size, 99_999, 100_000].into_iter();
        cache.reclaim(|| sample(readings.next().unwrap())).unwrap();
        assert_eq!(readings.len(), 0);
        assert_eq!(cache.stats().resident_bytes, size);
        assert!(cache.entries.contains_key(&(2, 2)));
    }

    #[test]
    fn recovery_requires_stable_headroom_and_stays_within_plan() {
        let (mut cache, size) = loaded(3);
        let mut readings = [99_999, 100_000].into_iter();
        cache.reclaim(|| sample(readings.next().unwrap())).unwrap();
        let healthy = || {
            Ok(Memory {
                total: 16 << 30,
                free: 8 << 30,
                used_by_engine: 500_000,
            })
        };
        for _ in 0..3 {
            cache.reclaim(healthy).unwrap();
        }
        cache.reclaim(|| sample(100_000)).unwrap();
        for _ in 0..3 {
            cache.reclaim(healthy).unwrap();
        }
        assert_eq!(cache.stats().limit_bytes, 2 * size);
        for _ in 0..10 {
            cache.reclaim(healthy).unwrap();
        }
        assert_eq!(cache.stats().limit_bytes, 3 * size);
        assert_eq!(cache.stats().resident_bytes, 2 * size);
        assert_eq!(cache.stats().pressure_recoveries, 1);
    }

    #[test]
    fn sustained_pressure_is_bounded_and_exhausts_reclaimable_bytes() {
        let (mut cache, _) = loaded(32);
        let mut calls = 0;
        let error = cache
            .reclaim(|| {
                calls += 1;
                sample(99_999)
            })
            .unwrap_err();
        assert_eq!(error.code, ErrorCode::DoesNotFit);
        assert_eq!(calls, 9);
        assert_eq!(cache.stats().resident_bytes, 0);
        for _ in 0..100 {
            assert_eq!(
                cache.reclaim(|| sample(99_999)).unwrap_err().code,
                ErrorCode::DoesNotFit
            );
        }
    }

    #[test]
    fn pressure_evicts_and_persistent_pressure_stops_execution() {
        let file = artifacts::ModelFile::open(&fixtures::tiny_model()).unwrap();
        let model = families::read_model(&file).unwrap();
        let FeedForward::Routed(layer) = &model.layers[2].feed_forward else {
            panic!()
        };
        let size = expert_bytes(&layer.experts[0]);
        let mut cache = ExpertCache::new(
            3 * size,
            size,
            Limits {
                reserve_percent: Some(10),
                most: None,
            },
        )
        .unwrap();
        cache.next_check = Instant::now() + Duration::from_secs(60);
        for i in 0..3 {
            cache.get((2, i), &layer.experts[i], &file.blob).unwrap();
        }
        let sample = |free| {
            Ok(Memory {
                total: (40 << 30) + 100 * size,
                free: (4u64 << 30) + free,
                used_by_engine: 5 * size,
            })
        };
        let mut readings = [9 * size, 10 * size].into_iter();
        cache.reclaim(|| sample(readings.next().unwrap())).unwrap();
        assert_eq!(cache.stats().resident_bytes, 2 * size);
        assert_eq!(cache.stats().limit_bytes, 2 * size);
        assert!(!cache.entries.contains_key(&(2, 0)));
        cache.get((2, 0), &layer.experts[0], &file.blob).unwrap();
        assert_eq!(cache.stats().resident_bytes, 2 * size);
        assert_eq!(
            cache.reclaim(|| sample(0)).unwrap_err().code,
            ErrorCode::DoesNotFit
        );
        assert_eq!(cache.stats().resident_bytes, 0);
        assert_eq!(
            cache.reclaim(|| sample(10 * size)).unwrap_err().code,
            ErrorCode::DoesNotFit
        );
    }
}
