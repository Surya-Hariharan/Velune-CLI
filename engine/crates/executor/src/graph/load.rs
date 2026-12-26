//! Reads weights from the file into device tables.
//!
//! Several threads read at once, because a drive is faster that way. The calling thread uploads
//! what arrives. While a model loads, the shaders compile at the same time.

use std::collections::HashMap;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{self, TryRecvError};
use std::time::{Duration, Instant};

use artifacts::{Blob, Tensor};
use contracts::{Context, EngineError, ErrorCode, Result};
use families::{ExpertSpec, FeedForward, Mixer, ModelSpec, RoutedSpec};
use kernels::gpu::UPLOAD_BATCH;
use kernels::gpu::resident::{Compute, Table};

use super::slots::tensors;

/// Threads that read at once, each with its own handle of the file.
pub const READERS: usize = 8;
/// The most bytes read at once.
const PART: u64 = 4 << 20;
/// Host memory for parts being read, waiting and uploaded, and for the upload batches.
pub fn host_bytes(spec: &ModelSpec) -> u64 {
    let experts = spec
        .layers
        .iter()
        .filter_map(|layer| match &layer.feed_forward {
            FeedForward::Dense(_) => None,
            FeedForward::Routed(routed) => tensors(&routed.experts[0])
                .map(|t| t.bytes)
                .into_iter()
                .max(),
        });
    let part = experts.max().unwrap_or(0).max(PART);
    (READERS as u64 + 3) * part + 2 * UPLOAD_BATCH
}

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
        // A prompt needs one slot in each layer.
        let least = fixed + layers.iter().map(|(bytes, _)| bytes).sum::<u64>();
        if least > limit {
            return Err(EngineError::new(
                ErrorCode::DoesNotFit,
                format!(
                    "the graph needs at least {} MiB of weights on the GPU, {} MiB may be used",
                    least.div_ceil(1 << 20),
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

/// Gives every layer one slot before any layer gets a second, so that no layer is left without.
/// `layers` are the size of an expert and how many there are.
fn distribute(mut budget: u64, layers: &[(u64, usize)]) -> Vec<usize> {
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

/// The matrices of an expert in one part each, so that they can be kept without a copy.
pub fn whole(expert: &ExpertSpec, index: usize) -> [Part; 3] {
    let tensors = tensors(expert);
    std::array::from_fn(|matrix| Part {
        matrix: 3 * index + matrix,
        start: 0,
        from: tensors[matrix].offset,
        bytes: tensors[matrix].bytes,
    })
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

/// What [`stream`] did.
#[derive(Default)]
pub struct Reads {
    pub bytes: u64,
    pub time: Duration,
    /// How long the caller waited, and the read calls of all threads added up.
    pub waited: Duration,
    pub busy: Duration,
}

/// Reads the parts on several threads and hands them to `arrived`, roughly in order.
pub fn stream(
    readers: &[Blob],
    parts: &[Part],
    mut arrived: impl FnMut(&Part, Vec<u8>) -> Result<()>,
) -> Result<Reads> {
    stream_beside(readers, parts, |next| match next {
        Some((part, bytes)) => arrived(part, bytes).map(|()| true),
        None => Ok(false),
    })
}

/// The same for a caller with other work. It gets `None` if no part is there yet, and returns
/// whether it did some of that work. At the end it is asked until nothing is left.
pub fn stream_beside(
    readers: &[Blob],
    parts: &[Part],
    work: impl FnMut(Option<(&Part, Vec<u8>)>) -> Result<bool>,
) -> Result<Reads> {
    stream_with(readers, parts, 1, |_| None, work)
}

/// Each reader takes its own destination once. Only complete reads leave
/// the worker, so an interrupted read cannot expose the previous weights.
pub(super) fn stream_with(
    readers: &[Blob],
    parts: &[Part],
    capacity: usize,
    buffer: impl Fn(&Part) -> Option<Vec<u8>> + Sync,
    mut work: impl FnMut(Option<(&Part, Vec<u8>)>) -> Result<bool>,
) -> Result<Reads> {
    let next = AtomicUsize::new(0);
    let started = Instant::now();
    let mut reads = Reads::default();
    rayon::in_place_scope(|scope| {
        let (sender, receiver) = mpsc::sync_channel::<Result<(&Part, Vec<u8>, Duration)>>(capacity);
        for blob in &readers[..readers.len().min(parts.len())] {
            let (sender, next, buffer) = (sender.clone(), &next, &buffer);
            scope.spawn(move |_| {
                while let Some(part) = parts.get(next.fetch_add(1, Ordering::Relaxed)) {
                    let started = Instant::now();
                    let mut bytes = buffer(part)
                        .filter(|b| b.len() as u64 == part.bytes)
                        .unwrap_or_else(|| vec![0; part.bytes as usize]);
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
        loop {
            let next = match receiver.try_recv() {
                Err(TryRecvError::Empty) => {
                    if work(None)? {
                        continue;
                    }
                    let asked = Instant::now();
                    let next = receiver.recv().ok();
                    reads.waited += asked.elapsed();
                    next
                }
                next => next.ok(),
            };
            let Some(next) = next else { break };
            let (part, bytes, busy) = next?;
            reads.busy += busy;
            reads.bytes += part.bytes;
            work(Some((part, bytes)))?;
        }
        reads.time = started.elapsed();
        while work(None)? {}
        Ok(reads)
    })
}

/// Fills the tables while `build` runs, and returns what it made. Experts are loaded only if all
/// of them have a slot.
pub fn load<T>(
    gpu: &Compute,
    readers: &[Blob],
    spec: &ModelSpec,
    placement: &Placement,
    laptop: Option<&super::thermal::Guard>,
    build: impl FnOnce(&Tables) -> Result<T>,
) -> Result<T> {
    let mut tables = Tables::default();
    let mut parts = Vec::new();
    // The table of each matrix, and where the matrix starts in it.
    let mut places = Vec::new();
    let check = || laptop.map_or(Ok(()), |g| g.poll(gpu));
    for tensor in single_matrices(spec) {
        check()?;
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
            check()?;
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
    // Keep the guard on the calling thread. A pause backpressures the bounded
    // reader queue, and a failed check drops the receiver and joins the readers.
    if laptop.is_some() {
        stream(readers, &parts, |part, bytes| {
            check()?;
            let (table, start) = &places[part.matrix];
            uploader.fill(table, start + part.start, &bytes)
        })?;
        uploader.flush()?;
        check()?;
        return build(&tables);
    }
    std::thread::scope(|scope| {
        let upload = scope.spawn(move || {
            stream(readers, &parts, |part, bytes| {
                let (table, start) = &places[part.matrix];
                uploader.fill(table, start + part.start, &bytes)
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

#[cfg(test)]
mod tests {
    use super::{Blob, Part, distribute, stream_with};

    #[test]
    fn token_queue_delivers_each_reserved_part_once_during_parallel_work() {
        use rayon::prelude::*;
        let file = Blob::open(&fixtures::tiny_model()).unwrap();
        let readers = [file.reopen().unwrap(), file];
        let parts: Vec<_> = (0..12)
            .map(|matrix| Part {
                matrix,
                start: 0,
                from: matrix as u64,
                bytes: 1,
            })
            .collect();
        let mut received = [false; 12];
        let mut worked = false;
        let reads = stream_with(
            &readers,
            &parts,
            parts.len(),
            |_| Some(vec![0]),
            |part| {
                if let Some((part, bytes)) = part {
                    assert!(!received[part.matrix]);
                    received[part.matrix] = true;
                    if part.matrix < 4 {
                        assert_eq!(bytes[0], b"GGUF"[part.matrix]);
                    }
                }
                if !worked {
                    assert_eq!((0..32).into_par_iter().sum::<usize>(), 496);
                    worked = true;
                    return Ok(true);
                }
                Ok(false)
            },
        )
        .unwrap();
        assert!(worked && received.into_iter().all(|seen| seen));
        assert_eq!(reads.bytes, 12);
    }

    #[test]
    fn a_short_read_never_delivers_leftover_weights() {
        let file = Blob::open(&fixtures::tiny_model()).unwrap();
        let part = Part {
            matrix: 0,
            start: 0,
            from: file.len() - 1,
            bytes: 4,
        };
        let result = stream_with(
            &[file],
            &[part],
            1,
            |_| Some(vec![42; 4]),
            |next| {
                assert!(next.is_none());
                Ok(false)
            },
        );
        assert!(result.is_err());
    }

    #[test]
    fn placement_spreads_whole_experts_and_skips_dense_layers() {
        let layers = [(0, 0), (12, 2), (16, 3), (12, 1)];
        assert_eq!(distribute(11, &layers), [0, 0, 0, 0]);
        assert_eq!(distribute(40, &layers), [0, 1, 1, 1]);
        assert_eq!(distribute(51, &layers), [0, 1, 1, 1]);
        assert_eq!(distribute(52, &layers), [0, 2, 1, 1]);
        assert_eq!(distribute(u64::MAX, &layers), [0, 2, 3, 1]);
    }
}
