//! Text-only LFM2 ChatML with incremental UTF-8 output and one sequence per request.
use crate::{predict::Runtime, tokenizer::Tokenizer};
use contracts::{EngineError, ErrorCode, Result};
use serde_json::{Value, json};
use std::io::Write;

fn invalid() -> EngineError {
    EngineError::invalid_request(
        "expected text messages, optional max_tokens and greedy temperature",
    )
}

fn prompt(tokenizer: &Tokenizer, request: &Value, capacity: usize) -> Result<Vec<u32>> {
    let messages = request["messages"]
        .as_array()
        .filter(|m| (1..=1024).contains(&m.len()))
        .ok_or_else(invalid)?;
    let mut tokens = vec![tokenizer.bos];
    let mut expected = "user";
    for (index, message) in messages.iter().enumerate() {
        if message.as_object().is_none_or(|v| v.len() != 2) {
            return Err(invalid());
        }
        let role = message["role"].as_str().ok_or_else(invalid)?;
        let content = message["content"].as_str().ok_or_else(invalid)?;
        if content.contains("<|") || !(role == expected || (role == "system" && index == 0)) {
            return Err(invalid());
        }
        expected = if role == "user" { "assistant" } else { "user" };
        tokens.push(tokenizer.start);
        tokenizer.encode(&format!("{role}\n{content}"), &mut tokens)?;
        tokens.push(tokenizer.end);
        tokenizer.encode("\n", &mut tokens)?;
        if tokens.len() >= capacity {
            return Err(too_long());
        }
    }
    if expected != "assistant" {
        return Err(invalid());
    }
    tokens.push(tokenizer.start);
    tokenizer.encode("assistant\n", &mut tokens)?;
    if tokens.len() >= capacity {
        return Err(too_long());
    }
    Ok(tokens)
}

fn too_long() -> EngineError {
    EngineError::new(
        ErrorCode::ContextExceeded,
        "prompt and completion exceed the configured context",
    )
}

fn emit(output: &mut impl Write, text: &str) -> Result<()> {
    if !text.is_empty() {
        writeln!(output, "{}", json!({"delta":text}))?;
        output.flush()?;
    }
    Ok(())
}

pub fn stream(worker: &Runtime, line: &[u8], output: &mut impl Write) -> Result<String> {
    let request: Value = serde_json::from_slice(line).map_err(|_| invalid())?;
    if request
        .as_object()
        .ok_or_else(invalid)?
        .keys()
        .any(|k| !matches!(k.as_str(), "messages" | "max_tokens" | "temperature"))
        || request
            .get("temperature")
            .is_some_and(|v| v.as_f64() != Some(0.0))
    {
        return Err(invalid());
    }
    let model = &worker.model;
    let tokenizer = worker.tokenizer.as_ref().ok_or_else(invalid)?;
    let workload = model.plan().workload;
    let capacity = workload.context as usize;
    let tokens = prompt(tokenizer, &request, capacity)?;
    let remaining = capacity - tokens.len();
    let count = match request.get("max_tokens") {
        None | Some(Value::Null) => remaining.min(512),
        Some(v) => v
            .as_u64()
            .and_then(|n| usize::try_from(n).ok())
            .filter(|&n| n > 0)
            .ok_or_else(invalid)?,
    };
    if count > remaining {
        return Err(too_long());
    }
    let mut seq = model.new_sequence(tokens.len() + count)?;
    let mut scores = Vec::new();
    for step in tokens.chunks(workload.tokens_per_step as usize) {
        scores = model.advance(&mut seq, step, &mut ())?;
    }
    let mut pending = Vec::new();
    let mut reason = "length";
    let mut generated = 0;
    for index in 0..count {
        let id = kernels::top_k(&scores, 1)[0] as u32;
        generated += 1;
        if id == tokenizer.eos || id == tokenizer.end {
            reason = "stop";
            break;
        }
        pending.extend_from_slice(tokenizer.piece(id));
        // Keep only an incomplete UTF-8 suffix for the next token.
        let n = match std::str::from_utf8(&pending) {
            Ok(_) => pending.len(),
            Err(e) if e.error_len().is_none() => e.valid_up_to(),
            Err(_) => pending.len(),
        };
        emit(output, &String::from_utf8_lossy(&pending[..n]))?;
        pending.drain(..n);
        if index + 1 < count {
            scores = model.advance(&mut seq, &[id], &mut ())?;
        }
    }
    emit(output, &String::from_utf8_lossy(&pending))?;
    Ok(json!({"done":true,"finish_reason":reason,"prompt_tokens":tokens.len(),"completion_tokens":generated}).to_string())
}
