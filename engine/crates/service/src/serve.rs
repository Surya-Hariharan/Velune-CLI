//! Private JSON-lines worker. The parent owns both pipes and the process lifetime.
//!
//! The line `{"cancel": true}` stops the request before it, and has no answer of its own.
use std::io::{self, BufRead, Read, Write};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError, SyncSender};
use std::time::{Duration, Instant};

use contracts::{EngineError, ErrorCode, Result};
use serde_json::{Value, json};

use crate::chat::Chat;
use crate::predict::Runtime;

const MAX_LINE: u64 = 1 << 20;
/// The worker ends after this long without a request.
const EXPIRES: Duration = Duration::from_secs(300);
/// Between two looks at the computer's memory without a request.
const IDLE_CHECK: Duration = Duration::from_secs(1);

/// A line, and the flag that stops its answer.
type Request = (Vec<u8>, Arc<AtomicBool>);

fn requests(tx: SyncSender<io::Result<Request>>) {
    let mut input = io::stdin().lock();
    // Each request has its own flag. A late cancellation must not stop the next one.
    let mut stop = Arc::<AtomicBool>::default();
    loop {
        let mut line = Vec::new();
        match input
            .by_ref()
            .take(MAX_LINE + 1)
            .read_until(b'\n', &mut line)
        {
            Ok(0) => return,
            Ok(_) if is_cancel(&line) => stop.store(true, Ordering::Relaxed),
            Ok(n) => {
                stop = Arc::default();
                if tx.send(Ok((line, Arc::clone(&stop)))).is_err() || n as u64 > MAX_LINE {
                    return;
                }
            }
            Err(e) => {
                let _ = tx.send(Err(e));
                return;
            }
        }
    }
}

fn is_cancel(line: &[u8]) -> bool {
    // Long lines are not read twice.
    line.len() < 64
        && serde_json::from_slice::<Value>(line).is_ok_and(|line| line == json!({"cancel": true}))
}

fn generate(worker: &Runtime, line: &[u8], stop: Arc<AtomicBool>) -> Result<String> {
    let invalid = || EngineError::invalid_request("expected tokens and count as unsigned integers");
    if line.len() as u64 > MAX_LINE {
        return Err(EngineError::invalid_request(
            "request exceeds 1 MiB, closing worker",
        ));
    }
    let mut request: Value = serde_json::from_slice(line).map_err(|_| invalid())?;
    let object = request
        .as_object_mut()
        .filter(|o| o.len() == 2)
        .ok_or_else(invalid)?;
    let count = object
        .get("count")
        .and_then(Value::as_u64)
        .and_then(|n| usize::try_from(n).ok())
        .ok_or_else(invalid)?;
    let tokens: Vec<u32> = serde_json::from_value(object.remove("tokens").ok_or_else(invalid)?)
        .map_err(|_| invalid())?;
    worker.generate(&tokens, count, false, stop)
}

pub fn run(path: &Path, args: &[&str], chat: bool) -> Result<()> {
    let mut limits = Vec::new();
    let mut context = None;
    for &arg in args {
        if let Some(value) = arg.strip_prefix("--context=") {
            if context.is_some() {
                return Err(EngineError::invalid_request("duplicate context"));
            }
            context = Some(
                value
                    .parse::<usize>()
                    .map_err(|_| EngineError::invalid_request("invalid context"))?,
            );
        } else {
            limits.push(arg);
        }
    }
    let capacity = context.ok_or_else(|| EngineError::invalid_request("--context is required"))?;
    let worker = Runtime::server(path, &limits, capacity, chat)?;
    let mut chat = Chat::new(&worker);
    let mut output = io::stdout().lock();
    writeln!(output, "{}", worker.ready())?;
    output.flush()?;
    // One request in flight, at most one waiting in the reader. Expire idle weights.
    let (tx, rx) = mpsc::sync_channel(0);
    std::thread::Builder::new().spawn(move || requests(tx))?;
    let mut idle = Instant::now();
    loop {
        let record = match rx.recv_timeout(IDLE_CHECK) {
            Ok(record) => record,
            Err(RecvTimeoutError::Timeout) if idle.elapsed() < EXPIRES => {
                worker.model.check_memory()?;
                continue;
            }
            Err(_) => return Ok(()),
        };
        let (line, stop) = record?;
        let response = match &mut chat {
            Some(chat) if line.len() as u64 <= MAX_LINE => chat.answer(&line, stop, &mut output),
            _ => generate(&worker, &line, stop),
        };
        // Release fixed allocations after a reserve breach or guarded execution failure.
        let stop = response.as_ref().is_err_and(|error| {
            error.code == ErrorCode::DoesNotFit
                || (error.code == ErrorCode::ExecutionFailed
                    && worker.model.expert_stats().peak_gpu_c.is_some())
        });
        let response = response.unwrap_or_else(|error| {
            json!({"error":{"code":error.code.name(), "message":error.message}}).to_string()
        });
        writeln!(output, "{response}")?;
        output.flush()?;
        if stop {
            return Ok(());
        }
        idle = Instant::now();
    }
}
