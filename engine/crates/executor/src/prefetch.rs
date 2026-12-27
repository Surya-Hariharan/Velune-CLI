//! One blocking reader per active read-ahead slot. All jobs use the pinned artifact handle.
//! Only the cache owner may submit, and only after reserving the full packed size.
use crate::feed_forward::Dense;
use artifacts::Blob;
use contracts::{EngineError, ErrorCode, Result};
use families::ExpertSpec;
use std::sync::mpsc::{self, Receiver, SyncSender};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

pub struct Reader {
    jobs: Option<SyncSender<(Blob, ExpertSpec)>>,
    results: Receiver<(Result<Dense>, Duration)>,
    worker: Option<JoinHandle<()>>,
}

impl Reader {
    pub fn start() -> std::io::Result<Self> {
        let (tx, rx) = mpsc::sync_channel::<(Blob, ExpertSpec)>(1);
        let (out, results) = mpsc::sync_channel(1);
        let worker = thread::Builder::new()
            .name("expert-reader".into())
            .spawn(move || {
                while let Ok((blob, spec)) = rx.recv() {
                    let start = Instant::now();
                    let value = Dense::load(&blob, &spec);
                    if out.send((value, start.elapsed())).is_err() {
                        break;
                    }
                }
            })?;
        Ok(Self {
            jobs: Some(tx),
            results,
            worker: Some(worker),
        })
    }

    pub fn submit(&self, blob: &Blob, spec: &ExpertSpec) -> bool {
        self.jobs
            .as_ref()
            .is_some_and(|tx| tx.try_send((blob.clone(), spec.clone())).is_ok())
    }

    pub fn finish(&self) -> Result<(Dense, Duration)> {
        let (value, elapsed) = self
            .results
            .recv()
            .map_err(|_| EngineError::new(ErrorCode::ExecutionFailed, "expert reader stopped"))?;
        Ok((value?, elapsed))
    }
}

impl Drop for Reader {
    fn drop(&mut self) {
        self.jobs.take();
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}
