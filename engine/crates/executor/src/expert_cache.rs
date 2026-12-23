//! Keeps recently used experts in memory, never more than a fixed number of bytes.
//!
//! A mixture-of-experts model uses only a few experts for each token. The rest can stay in the
//! model file. When the cache is full, the expert that was not used for the longest time makes
//! room. That happens before the new one is read, so the limit holds at every moment.
//!
//! The size of the cache changes the speed, never the result.

use std::collections::HashMap;
use std::sync::Arc;
use std::time::{Duration, Instant};

use artifacts::Blob;
use contracts::{EngineError, ErrorCode, Result};
use families::ExpertSpec;

use crate::feed_forward::Dense;

/// An expert's layer and its number in that layer.
pub type ExpertId = (usize, usize);

pub struct ExpertCache {
    limit: u64,
    used: u64,
    entries: HashMap<ExpertId, Entry>,
    /// Counts lookups. It orders the entries by their last use.
    clock: u64,
    stats: ExpertStats,
}

struct Entry {
    expert: Arc<Dense>,
    bytes: u64,
    last_used: u64,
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
    /// The most bytes the cache ever held.
    pub peak_bytes: u64,
}

impl ExpertCache {
    /// `largest` is the size of the largest expert. A cache that cannot hold it would never work.
    pub fn new(limit: u64, largest: u64) -> Result<Self> {
        if limit < largest {
            return Err(EngineError::new(
                ErrorCode::DoesNotFit,
                format!("{limit} bytes for experts, but one expert needs {largest}"),
            ));
        }
        Ok(Self {
            limit,
            used: 0,
            entries: HashMap::new(),
            clock: 0,
            stats: ExpertStats::default(),
        })
    }

    pub fn stats(&self) -> ExpertStats {
        self.stats
    }

    /// The expert, read from the file if it is not in memory.
    ///
    /// Drop the result before the next call. An evicted expert only frees its memory when nobody
    /// uses it any more.
    pub fn get(&mut self, id: ExpertId, spec: &ExpertSpec, blob: &Blob) -> Result<Arc<Dense>> {
        self.clock += 1;
        if let Some(entry) = self.entries.get_mut(&id) {
            entry.last_used = self.clock;
            self.stats.hits += 1;
            return Ok(Arc::clone(&entry.expert));
        }

        let bytes = expert_bytes(spec);
        self.make_room(bytes);
        let started = Instant::now();
        let expert = Arc::new(Dense::load(blob, spec)?);
        self.stats.read_time += started.elapsed();
        self.stats.misses += 1;
        self.stats.bytes_read += bytes;

        self.used += bytes;
        self.stats.peak_bytes = self.stats.peak_bytes.max(self.used);
        let entry = Entry {
            expert: Arc::clone(&expert),
            bytes,
            last_used: self.clock,
        };
        self.entries.insert(id, entry);
        Ok(expert)
    }

    fn make_room(&mut self, bytes: u64) {
        while self.used + bytes > self.limit {
            let oldest = self.entries.iter().min_by_key(|(_, entry)| entry.last_used);
            let Some((&id, _)) = oldest else {
                return; // The cache is empty, and `new` made sure one expert fits.
            };
            if let Some(entry) = self.entries.remove(&id) {
                self.used -= entry.bytes;
            }
        }
    }
}

pub fn expert_bytes(spec: &ExpertSpec) -> u64 {
    spec.gate.bytes + spec.up.bytes + spec.down.bytes
}
