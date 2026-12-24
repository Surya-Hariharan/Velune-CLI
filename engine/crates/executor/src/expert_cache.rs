//! Keeps recently used experts in memory, never more than a fixed number of bytes.
//!
//! A mixture-of-experts model uses only a few experts for each token. The rest can stay in the
//! model file. When the cache is full, recent use and a bounded frequency bonus decide what makes
//! room. That happens before the new one is read, so the limit holds at every moment.
//!
//! The size of the cache changes the speed, never the result.

#[cfg(any(test, feature = "gpu"))]
mod residency;
use std::collections::{HashMap, VecDeque};
use std::time::{Duration, Instant};

use artifacts::Blob;
use contracts::{EngineError, ErrorCode, Result};
use families::ExpertSpec;
use planner::{Limits, Memory};

use crate::feed_forward::Dense;

#[cfg(feature = "gpu")]
struct DeviceBank {
    gpu: kernels::gpu::Gpu,
    remaining: Vec<usize>,
    next_sample: Instant,
    sampled_bytes: u64,
    reuse: HashMap<usize, residency::Window>,
    uploads_disabled: bool,
    shared: HashMap<usize, crate::feed_forward::device::Expert>,
    entries: HashMap<ExpertId, crate::feed_forward::device::Expert>,
}

/// Reserve whole slots across routed layers before admitting a second expert
/// from any layer. A long first prompt cannot monopolize VRAM in layer zero.
#[cfg(any(feature = "gpu", test))]
pub(crate) fn distribute(mut budget: u64, layers: &[(u64, usize)]) -> Vec<usize> {
    let mut slots = vec![0; layers.len()];
    loop {
        let before = budget;
        for (count, &(size, capacity)) in slots.iter_mut().zip(layers) {
            if size != 0 && size <= budget && *count < capacity {
                budget -= size;
                *count += 1;
            }
        }
        if before == budget {
            return slots;
        }
    }
}

/// An expert's layer and its number in that layer.
pub type ExpertId = (usize, usize);

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Placement {
    #[default]
    First,
    Prompt,
    PromptCpu,
    Adaptive,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Admission {
    Skip,
    BeforeCompute,
    AfterCompute,
}

pub struct ExpertCache {
    pub placement: Placement,
    #[cfg(feature = "gpu")]
    device: Option<DeviceBank>,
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
    pub gpu_expert_rows: u64,
    pub device_plan: planner::DevicePlan,
    pub device_free: Option<u64>,
    pub device_free_low: Option<u64>,
    pub pooled_bytes: u64,
    pub allocator_bytes: Option<(u64, u64)>,
    pub device_releases: u64,
    pub device_bytes: u64,
    pub shared_bytes: u64,
    pub shared_forwards: u64,
    pub device_hits: u64,
    pub device_forwards: u64,
    pub device_uploads: u64,
    pub device_evictions: u64,
    pub device_submissions: u64,
    pub device_slots: usize,
    pub device_budget: u64,
    pub device_fallbacks: u64,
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
            placement: Placement::First,
            #[cfg(feature = "gpu")]
            device: None,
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
            #[cfg(feature = "gpu")]
            allocator_bytes: self.device.as_ref().and_then(|bank| bank.gpu.allocations()),
            #[cfg(feature = "gpu")]
            pooled_bytes: self.device.as_ref().map_or(0, |b| b.gpu.pooled_bytes()),
            #[cfg(feature = "gpu")]
            gpu: self
                .device
                .as_ref()
                .map_or(self.stats.gpu, |b| b.gpu.stats()),
            resident_bytes: self.used,
            limit_bytes: self.limit,
            ..self.stats
        }
    }

    #[cfg(feature = "gpu")]
    pub fn enable_gpu<'a>(
        &mut self,
        budget: u64,
        layers: &[(u64, usize)],
        shared: impl Iterator<Item = (usize, &'a Dense)>,
    ) -> Result<String> {
        let remaining = distribute(budget, layers);
        if self.device.is_some() || self.clock != 0 || remaining.iter().all(|&n| n == 0) {
            return Err(EngineError::invalid_request(
                "GPU bank must be configured once before use, with room for one expert",
            ));
        }
        let gpu = kernels::gpu::Gpu::open()?;
        let reading = gpu
            .memory()
            .map(|(total, free)| planner::DeviceReading { total, free });
        self.stats.device_plan = planner::DevicePlan::new(budget, reading)?;
        self.stats.device_free = reading.map(|r| r.free);
        self.stats.device_free_low = self.stats.device_free;
        let mut resident = HashMap::new();
        let cap = (budget / 4)
            .min(budget.saturating_sub(layers.iter().map(|&(size, _)| size).max().unwrap_or(0)));
        for (id, dense) in shared {
            let bytes = dense.device_bytes();
            if bytes > cap - self.stats.shared_bytes {
                continue;
            }
            let Ok(expert) = crate::feed_forward::device::Expert::upload(&gpu, dense) else {
                self.stats.device_fallbacks += 1;
                break;
            };
            resident.insert(id, expert);
            self.stats.shared_bytes += bytes;
        }
        gpu.flush_uploads()?;
        self.stats.device_budget = budget - self.stats.shared_bytes;
        let remaining = distribute(self.stats.device_budget, layers);
        self.stats.device_slots = remaining.iter().sum();
        let name = gpu.name.clone();
        self.device = Some(DeviceBank {
            gpu,
            remaining,
            next_sample: Instant::now(),
            sampled_bytes: 0,
            reuse: HashMap::new(),
            uploads_disabled: false,
            shared: resident,
            entries: HashMap::new(),
        });
        Ok(name)
    }

    /// Called only between layers. A resident group may refer to its
    /// entries until its last mapped output has been consumed.
    #[cfg(feature = "gpu")]
    pub fn check_device(&mut self) {
        let Some(initial) = self.stats.device_plan.initial else {
            return;
        };
        let Some(bank) = self.device.as_mut() else {
            return;
        };
        let weights = self.stats.device_bytes + self.stats.shared_bytes;
        if Instant::now() < bank.next_sample
            && weights.saturating_sub(bank.sampled_bytes) < 64 << 20
        {
            return;
        }
        bank.next_sample = Instant::now() + Duration::from_millis(250);
        bank.sampled_bytes = weights;
        self.stats.device_free = bank.gpu.memory().map(|(_, free)| free);
        if let Some(free) = self.stats.device_free {
            self.stats.device_free_low = Some(self.stats.device_free_low.unwrap_or(free).min(free));
            if free >= initial.reserve() {
                return;
            }
        }
        // Once live protection is lost or the reserve is breached, drop
        // the whole bank (including allocator pools). The file remains
        // authoritative and the host plan already fits one streamed expert.
        self.stats.gpu = bank.gpu.stats();
        self.device = None;
        self.stats.device_releases += 1;
        self.stats.device_fallbacks += 1;
        self.stats.device_bytes = 0;
        self.stats.shared_bytes = 0;
        self.stats.device_slots = 0;
        self.stats.device_budget = 0;
    }

    pub fn dense(&mut self, layer: usize, dense: &Dense, input: &[f32]) -> Result<Vec<f32>> {
        #[cfg(feature = "gpu")]
        if let Some(bank) = &self.device
            && let Some(resident) = bank.shared.get(&layer)
        {
            self.stats.shared_forwards += 1;
            return resident.forward(&bank.gpu, input);
        }
        let _ = layer;
        Ok(dense.forward(input))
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

    #[cfg(feature = "gpu")]
    pub fn flush_uploads(&self) -> Result<()> {
        if let Some(bank) = &self.device {
            bank.gpu.flush_uploads()?;
        }
        Ok(())
    }

    pub fn free_slots(&self, layer: usize) -> usize {
        #[cfg(feature = "gpu")]
        if let Some(bank) = &self.device {
            return bank.remaining[layer];
        }
        let _ = layer;
        0
    }

    pub fn on_device(&self, id: ExpertId) -> bool {
        #[cfg(feature = "gpu")]
        if let Some(bank) = &self.device {
            return bank.entries.contains_key(&id);
        }
        let _ = id;
        false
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
            if self.entries.contains_key(&id)
                || self.on_device(id)
                || bytes > self.limit.saturating_sub(reserved)
            {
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

    #[cfg(feature = "gpu")]
    pub fn start_group(
        &mut self,
        layer: usize,
        group: &[(usize, Vec<f32>)],
        resident_hit: bool,
    ) -> Result<kernels::gpu::Pending> {
        self.check_pressure()?;
        let bank = self.device.as_ref().expect("resident work requires a bank");
        let jobs = group
            .iter()
            .map(|(id, x)| bank.entries[&(layer, *id)].job(x))
            .collect::<Vec<_>>();
        let result = bank.gpu.start_experts(&jobs)?;
        let count = jobs.len() as u64;
        self.stats.gpu_expert_rows += jobs.iter().map(|job| job.rows()).sum::<u64>();
        self.stats.device_submissions += 1;
        self.stats.device_forwards += count;
        // New admissions already counted their host lookup in get().
        if resident_hit {
            self.stats.device_hits += count;
            self.stats.hits += count;
        }
        Ok(result)
    }

    #[cfg(feature = "gpu")]
    pub fn complete_resident(&self, pending: kernels::gpu::Pending) -> Result<Vec<f32>> {
        self.device
            .as_ref()
            .expect("bank is held for the layer")
            .gpu
            .complete(pending)
    }

    /// Return CPU results immediately or defer a newly resident expert to
    /// the layer's GPU batch. No reference into the host cache escapes.
    pub fn execute<'a>(
        &mut self,
        id: ExpertId,
        spec: &ExpertSpec,
        blob: &Blob,
        gather: impl FnOnce() -> Vec<f32>,
        next: impl Iterator<Item = (ExpertId, &'a ExpertSpec)>,
        admission: Admission,
    ) -> Result<Option<Vec<f32>>> {
        #[cfg(not(feature = "gpu"))]
        let _ = admission;
        if self
            .pending
            .front()
            .is_some_and(|&(queued, _)| queued == id)
        {
            self.finish_read();
        }
        debug_assert!(!self.on_device(id), "resident groups are submitted first");
        self.get(id, spec, blob)?;
        #[cfg(feature = "gpu")]
        if admission == Admission::BeforeCompute {
            self.promote(id, spec);
        }
        self.schedule(id, next, blob);
        #[cfg(feature = "gpu")]
        if self.on_device(id) {
            return Ok(None);
        }
        let inputs = gather();
        let started = Instant::now();
        let result = self.entries[&id].expert.forward(&inputs);
        self.stats.cpu_expert_time += started.elapsed();
        self.stats.cpu_expert_rows += (inputs.len() / spec.gate.dims[0] as usize) as u64;
        // schedule() pins the current host entry for the entire calculation.
        #[cfg(feature = "gpu")]
        if admission == Admission::AfterCompute {
            self.promote(id, spec);
        }
        Ok(Some(result))
    }

    #[cfg(feature = "gpu")]
    fn promote(&mut self, id: ExpertId, spec: &ExpertSpec) {
        let Some(bank) = &mut self.device else { return };
        let bytes = residency::device_bytes(spec);
        if bank.remaining[id.0] == 0 || bytes > self.stats.device_budget - self.stats.device_bytes {
            return;
        }
        match crate::feed_forward::device::Expert::upload(&bank.gpu, &self.entries[&id].expert) {
            Ok(expert) => {
                self.stats.device_uploads += 1;
                bank.remaining[id.0] -= 1;
                self.used -= self.entries.remove(&id).expect("fresh cache entry").bytes;
                self.stats.device_bytes += bytes;
                bank.entries.insert(id, expert);
            }
            Err(_) => {
                bank.uploads_disabled = true;
                bank.remaining.fill(0);
                self.stats.device_fallbacks += 1;
            }
        }
    }

    /// Measure at layer and expert boundaries, never while an expert is borrowed.
    pub fn check_pressure(&mut self) -> Result<()> {
        if Instant::now() < self.next_check {
            return Ok(());
        }
        // Convert all reservations to evictable entries before measuring.
        self.drain_reads();
        #[cfg(feature = "gpu")]
        self.flush_uploads()?;
        self.reclaim(Memory::measure)?;
        self.next_check = Instant::now() + Duration::from_millis(250);
        Ok(())
    }

    fn reclaim(&mut self, mut measure: impl FnMut() -> Result<Memory>) -> Result<()> {
        let mut headroom = measure()?.headroom(&self.limits)?;
        // Preserve transfer credit after a late resize too. Sampling RSS already
        // includes the driver and any outstanding submitted activation buffers.
        #[cfg(feature = "gpu")]
        if self.device.is_some() {
            let spare = 2 * kernels::gpu::UPLOAD_BATCH;
            let target = (i128::from(self.used) + headroom - i128::from(spare)).max(0) as u64;
            if target < self.used {
                self.trim_to(target);
                headroom = measure()?.headroom(&self.limits)?;
            }
            if headroom >= 0 {
                headroom = (headroom - i128::from(spare)).max(0);
            }
        }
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

    #[test]
    fn placement_spreads_whole_experts_and_skips_dense_layers() {
        let layers = [(0, 0), (12, 2), (16, 3), (12, 1)];
        assert_eq!(distribute(11, &layers), [0, 0, 0, 0]);
        assert_eq!(distribute(40, &layers), [0, 1, 1, 1]);
        assert_eq!(distribute(51, &layers), [0, 1, 1, 1]);
        assert_eq!(distribute(52, &layers), [0, 2, 1, 1]);
        assert_eq!(distribute(u64::MAX, &layers), [0, 2, 3, 1]);
    }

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
                reserve_percent: 10,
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
            total: 1_000_000,
            free,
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
                total: 1 << 30,
                free: 1 << 29,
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
                reserve_percent: 10,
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
                total: 100 * size,
                free,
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
