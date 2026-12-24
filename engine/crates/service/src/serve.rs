//! Private JSON-lines worker. The parent owns both pipes and the process lifetime.
use std::io::{self, BufRead, Read, Write};
use std::path::Path;
use std::sync::mpsc::{self, SyncSender};
use std::time::Duration;

use contracts::{EngineError, Result};
use serde_json::{Value, json};

use crate::predict::Runtime;

const MAX_LINE: u64 = 1 << 20;

fn requests(tx: SyncSender<io::Result<Vec<u8>>>) {
    let mut input = io::stdin().lock();
    loop {
        let mut line = Vec::new();
        match input
            .by_ref()
            .take(MAX_LINE + 1)
            .read_until(b'\n', &mut line)
        {
            Ok(0) => return,
            Ok(n) => {
                if tx.send(Ok(line)).is_err() || n as u64 > MAX_LINE {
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

fn generate(worker: &Runtime, line: &[u8]) -> Result<String> {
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
    worker.generate(&tokens, count, false)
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
    let mut output = io::stdout().lock();
    writeln!(output, "{}", worker.ready())?;
    output.flush()?;
    // One request in flight, at most one waiting in the reader. Expire idle weights.
    let (tx, rx) = mpsc::sync_channel(0);
    std::thread::Builder::new().spawn(move || requests(tx))?;
    while let Ok(record) = rx.recv_timeout(Duration::from_secs(300)) {
        let line = record?;
        let response = if chat && line.len() as u64 <= MAX_LINE {
            crate::chat::stream(&worker, &line, &mut output)
        } else {
            generate(&worker, &line)
        }
        .unwrap_or_else(|error| {
            json!({"error":{"code":error.code.name(), "message":error.message}}).to_string()
        });
        writeln!(output, "{response}")?;
        output.flush()?;
    }
    Ok(())
}
