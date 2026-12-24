//! Reads weights from the file into device tables.
//!
//! Several threads read at once, because a drive is faster that way. The calling thread uploads
//! what arrives. While a model loads, the shaders compile at the same time.

use std::collections::HashMap;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc;
use std::time::{Duration, Instant};

use artifacts::{Blob, Tensor};
use contracts::{Context, EngineError, ErrorCode, Result};
use families::{FeedForward, Mixer, ModelSpec, RoutedSpec};
use kernels::gpu::UPLOAD_BATCH;
use kernels::gpu::resident::{Compute, Table};

use super::slots::tensors;
use crate::expert_cache::distribute;

/// Threads that read at once, each with its own handle of the file.
pub const READERS: usize = 8;
/// The most bytes read at once.
const PART: u64 = 4 << 20;
/// Host memory for parts being read, waiting and uploaded, and for the upload batches.
pub const HOST_BYTES: u64 = (READERS as u64 + 3) * PART + 2 * UPLOAD_BATCH;

/// The tables by the place of their first matrix in the file.
#[derive(Default)]
pub struct Tables(HashMap<u64, Table>);

impl Tables {
    pub fn get(&self, tensor: &Tensor) -> Result<&Table> {
        self.0
            .get(&tensor.offset)
            .ok_or_else(|| EngineError::unsupported("this tensor on the device"))
            .at(&tensor.name)
    }
}

/// How many experts of each layer have a slot on the device.
pub struct Placement {
    /// 0 for a layer without experts.
    pub slots: Vec<usize>,
    /// Every expert has a slot, so the device can choose them itself.
    pub complete: bool,
    /// Bytes of all tables.
    pub bytes: u64,
}

impl Placement {
    /// Divides `limit` bytes. Everything but the experts must fit.
    pub fn new(spec: &ModelSpec, limit: u64) -> Result<Self> {
        let size = |tensor: &Tensor| Table::device_bytes(tensor.encoding, tensor.bytes);
        let mut fixed = 0;
        for tensor in single_matrices(spec) {
            fixed += size(tensor).at(&tensor.name)?;
        }
        let mut layers = Vec::new();
        for layer in &spec.layers {
            layers.push(match &layer.feed_forward {
                FeedForward::Dense(_) => (0, 0),
                FeedForward::Routed(routed) => {
                    let parts = tensors(&routed.experts[0]).map(size);
                    let bytes = parts.into_iter().sum::<Result<u64>>()?;
                    (bytes, routed.experts.len())
                }
            });
        }
        let slots = distribute(limit.saturating_sub(fixed), &layers);
        let few = spec.layers.iter().zip(&slots).any(|(layer, &slots)| {
            matches!(&layer.feed_forward, FeedForward::Routed(r) if slots < r.used)
        });
        if few || fixed > limit {
            let least = spec.layers.iter().zip(&layers).map(|(layer, (bytes, _))| {
                match &layer.feed_forward {
                    FeedForward::Dense(_) => 0,
                    FeedForward::Routed(routed) => bytes * routed.used as u64,
                }
            });
            return Err(EngineError::new(
                ErrorCode::DoesNotFit,
                format!(
                    "the graph needs at least {} MiB of weights on the GPU, --gpu-mib allows {}",
                    (fixed + least.sum::<u64>()).div_ceil(1 << 20),
                    limit >> 20
                ),
            ));
        }
        let used = slots
            .iter()
            .zip(&layers)
            .map(|(&n, (size, _))| n as u64 * size);
        Ok(Self {
            bytes: fixed + used.sum::<u64>(),
            complete: slots
                .iter()
                .zip(&layers)
                .all(|(slots, (_, all))| slots == all),
            slots,
        })
    }
}

/// Every matrix except the experts.
fn single_matrices(spec: &ModelSpec) -> Vec<&Tensor> {
    let mut all = vec![spec.output.as_ref().unwrap_or(&spec.embedding)];
    for layer in &spec.layers {
        match &layer.mixer {
            Mixer::Attention(a) => all.extend([&a.query, &a.key, &a.value, &a.output]),
            Mixer::ShortConv(c) => all.extend([&c.input, &c.output]),
        }
        match &layer.feed_forward {
            FeedForward::Dense(dense) => all.extend(tensors(dense)),
            FeedForward::Routed(routed) => all.push(&routed.router),
        }
    }
    all
}

/// A few megabytes of a matrix.
pub struct Part {
    /// The matrix, counted by the caller.
    pub matrix: usize,
    /// Where the part starts in the matrix.
    pub start: u64,
    from: u64,
    bytes: u64,
}

pub fn split(tensor: &Tensor, matrix: usize) -> Result<Vec<Part>> {
    let most = Table::whole_blocks(tensor.encoding, PART)?;
    let part = |start: u64| Part {
        matrix,
        start,
        from: tensor.offset + start,
        bytes: most.min(tensor.bytes - start),
    };
    let starts = (0..tensor.bytes).step_by(most as usize);
    Ok(starts.map(part).collect())
}

/// How long the caller of [`stream`] waited, and the read calls of all threads added up.
#[derive(Default)]
pub struct ReadTimes {
    pub waited: Duration,
    pub busy: Duration,
}

/// Reads the parts on several threads and hands them to `arrived`, roughly in order.
pub fn stream(
    readers: &[Blob],
    parts: &[Part],
    mut arrived: impl FnMut(&Part, &[u8]) -> Result<()>,
) -> Result<ReadTimes> {
    let next = AtomicUsize::new(0);
    let mut times = ReadTimes::default();
    rayon::in_place_scope(|scope| {
        let (sender, receiver) = mpsc::sync_channel::<Result<(&Part, Vec<u8>, Duration)>>(1);
        for blob in &readers[..readers.len().min(parts.len())] {
            let (sender, next) = (sender.clone(), &next);
            scope.spawn(move |_| {
                while let Some(part) = parts.get(next.fetch_add(1, Ordering::Relaxed)) {
                    let started = Instant::now();
                    let mut bytes = vec![0; part.bytes as usize];
                    let read = blob.read_exact_at(&mut bytes, part.from);
                    let busy = started.elapsed();
                    // The other side stops listening after an error.
                    if sender.send(read.map(|()| (part, bytes, busy))).is_err() {
                        return;
                    }
                }
            });
        }
        drop(sender);
        let mut asked = Instant::now();
        while let Ok(part) = receiver.recv() {
            let (part, bytes, busy) = part?;
            times.waited += asked.elapsed();
            times.busy += busy;
            arrived(part, &bytes)?;
            asked = Instant::now();
        }
        Ok(times)
    })
}

/// Fills the tables while `build` runs, and returns what it made. Experts are loaded only if all
/// of them have a slot.
pub fn load<T>(
    gpu: &Compute,
    readers: &[Blob],
    spec: &ModelSpec,
    placement: &Placement,
    build: impl FnOnce(&Tables) -> Result<T>,
) -> Result<T> {
    let mut tables = Tables::default();
    let mut parts = Vec::new();
    // The table of each matrix, and where the matrix starts in it.
    let mut places = Vec::new();
    for tensor in single_matrices(spec) {
        let table = reserve(gpu, tensor, 1)?;
        parts.extend(split(tensor, places.len())?);
        places.push((table.clone(), 0));
        tables.0.insert(tensor.offset, table);
    }
    for (layer, &slots) in spec.layers.iter().zip(&placement.slots) {
        let FeedForward::Routed(routed) = &layer.feed_forward else {
            continue;
        };
        for (index, first) in tensors(&routed.experts[0]).into_iter().enumerate() {
            let table = reserve(gpu, first, slots)?;
            for (slot, tensor) in same_form(routed, index)?.into_iter().enumerate() {
                if placement.complete {
                    parts.extend(split(tensor, places.len())?);
                    places.push((table.clone(), slot as u64 * tensor.bytes));
                }
            }
            tables.0.insert(first.offset, table);
        }
    }
    parts.sort_unstable_by_key(|part| part.from);

    let mut uploader = gpu.uploader();
    std::thread::scope(|scope| {
        let upload = scope.spawn(move || {
            stream(readers, &parts, |part, bytes| {
                let (table, start) = &places[part.matrix];
                uploader.fill(table, start + part.start, bytes)
            })?;
            uploader.flush()
        });
        let built = build(&tables);
        upload.join().expect("the uploader does not panic")?;
        built
    })
}

fn reserve(gpu: &Compute, tensor: &Tensor, count: usize) -> Result<Table> {
    let &[columns, rows] = tensor.dims.as_slice() else {
        return Err(EngineError::unsupported("this is not a matrix")).at(&tensor.name);
    };
    let shape = [columns as usize, rows as usize, count];
    gpu.table(tensor.encoding, shape).at(&tensor.name)
}

/// One of the three matrices of every expert. They share a table, so they must be alike.
fn same_form(routed: &RoutedSpec, index: usize) -> Result<Vec<&Tensor>> {
    let all: Vec<&Tensor> = routed.experts.iter().map(|e| tensors(e)[index]).collect();
    let form = |tensor: &Tensor| (tensor.encoding, tensor.dims.clone());
    match all.iter().find(|tensor| form(tensor) != form(all[0])) {
        None => Ok(all),
        Some(other) => Err(EngineError::unsupported("experts differ in form")).at(&other.name),
    }
}
