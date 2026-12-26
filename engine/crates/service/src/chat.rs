//! Text-only LFM2 ChatML with incremental UTF-8 output.
//!
//! The model keeps what it has read. A request that continues the conversation reads only what is
//! new.
use crate::{backend::Backend, predict::Runtime, sampling::Sampler, tokenizer::Tokenizer};
use contracts::{EngineError, ErrorCode, Result};
use executor::Sequence;
use serde_json::{Value, json};
use std::io::Write;
use std::sync::Arc;
use std::sync::atomic::AtomicBool;

fn invalid() -> EngineError {
    EngineError::invalid_request("expected text messages and supported chat options")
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
        if !(role == expected || (role == "system" && index == 0)) {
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

fn stops(request: &Value) -> Result<Vec<&[u8]>> {
    let bad =
        || EngineError::invalid_request("stop must be one to four strings of 1 to 256 bytes each");
    let Some(value) = request.get("stop") else {
        return Ok(Vec::new());
    };
    let list = match value {
        Value::String(_) => std::slice::from_ref(value),
        Value::Array(values) if (1..=4).contains(&values.len()) => values.as_slice(),
        _ => return Err(bad()),
    };
    list.iter()
        .map(|v| {
            v.as_str()
                .filter(|s| (1..=256).contains(&s.len()))
                .map(str::as_bytes)
                .ok_or_else(bad)
        })
        .collect()
}

/// Stop before the earliest complete marker. Keep a possible prefix private
/// until the next token proves whether it belongs to the answer.
fn visible(bytes: &[u8], stops: &[&[u8]], final_piece: bool) -> (usize, bool) {
    if let Some(end) = stops
        .iter()
        .filter_map(|s| bytes.windows(s.len()).position(|w| w == *s))
        .min()
    {
        return (end, true);
    }
    if final_piece {
        return (bytes.len(), false);
    }
    let mut n = match std::str::from_utf8(bytes) {
        Err(e) if e.error_len().is_none() => e.valid_up_to(),
        _ => bytes.len(),
    };
    for stop in stops {
        let max = bytes.len().min(stop.len() - 1);
        if let Some(k) = (1..=max).rev().find(|&k| bytes.ends_with(&stop[..k])) {
            n = n.min(bytes.len() - k);
        }
    }
    (n, false)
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

/// How much of the text `read` can stay when `prompt` comes next. Short convolutions remember only
/// the last few tokens, so a text can continue at its end or at the mark, or start again with 0.
/// The prompt's last token is always read, for the scores after it.
fn kept(read: &[u32], mark: usize, prompt: &[u32]) -> usize {
    let same = read.iter().zip(&prompt[..prompt.len() - 1]);
    let same = same.take_while(|(old, new)| old == new).count();
    if same == read.len() {
        same
    } else if mark <= same {
        mark
    } else {
        0
    }
}

pub struct Chat<'a> {
    model: &'a Backend,
    tokenizer: &'a Tokenizer,
    sequence: Option<Sequence>,
    /// The tokens the model has read.
    read: Vec<u32>,
}

impl<'a> Chat<'a> {
    /// `None` if the worker was started without a tokenizer.
    pub fn new(worker: &'a Runtime) -> Option<Self> {
        Some(Self {
            model: &worker.model,
            tokenizer: worker.tokenizer.as_ref()?,
            sequence: None,
            read: Vec::new(),
        })
    }

    pub fn answer(
        &mut self,
        line: &[u8],
        stop: Arc<AtomicBool>,
        output: &mut impl Write,
    ) -> Result<String> {
        let request: Value = serde_json::from_slice(line).map_err(|_| invalid())?;
        if request.as_object().ok_or_else(invalid)?.keys().any(|k| {
            !matches!(
                k.as_str(),
                "messages"
                    | "max_tokens"
                    | "temperature"
                    | "top_p"
                    | "seed"
                    | "repetition_penalty"
                    | "stop"
            )
        }) {
            return Err(invalid());
        }
        let sampler = Sampler::parse(&request)?;
        let stops = stops(&request)?;
        let capacity = self.model.plan().workload.context as usize;
        let tokens = prompt(self.tokenizer, &request, capacity)?;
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
        let reused = self.resume(&tokens, stop)?;
        let mut generated = 0;
        let reason = match self.generate(&tokens, count, &mut generated, output, sampler, &stops) {
            Err(error) if error.code == ErrorCode::Cancelled => "cancelled",
            reason => reason?,
        };
        Ok(json!({
            "done": true,
            "finish_reason": reason,
            "prompt_tokens": tokens.len(),
            "reused_tokens": reused,
            "completion_tokens": generated,
        })
        .to_string())
    }

    /// Goes back to where `prompt` differs from the text so far. Returns the tokens that stay.
    fn resume(&mut self, prompt: &[u32], stop: Arc<AtomicBool>) -> Result<usize> {
        let mark = self.sequence.as_ref().and_then(Sequence::marked);
        let kept = kept(&self.read, mark.unwrap_or(0), prompt);
        let all = kept == self.read.len();
        self.read.truncate(kept);
        // The model holds one text at a time, so the old one goes first.
        let mut sequence = match self.sequence.take().filter(|_| kept > 0) {
            Some(sequence) => sequence,
            None => self
                .model
                .new_sequence(self.model.plan().workload.context as usize)?,
        };
        if !all && kept > 0 {
            self.model.rewind(&mut sequence)?;
        }
        sequence.stop_on(stop);
        self.sequence = Some(sequence);
        Ok(kept)
    }

    fn generate(
        &mut self,
        prompt: &[u32],
        count: usize,
        generated: &mut usize,
        output: &mut impl Write,
        mut sampler: Sampler,
        stops: &[&[u8]],
    ) -> Result<&'static str> {
        let (before, last) = prompt.split_at(prompt.len() - 1);
        let new = &before[self.read.len()..];
        for step in new.chunks(self.model.plan().workload.tokens_per_step as usize) {
            self.advance(step)?;
        }
        // The next request may bring the answer back in other words, or start it with a line break
        // that joins the last token. What comes before stays the same.
        if let Some(sequence) = &mut self.sequence {
            self.model.mark(sequence)?;
        }
        let mut scores = self.advance(last)?;
        let mut pending = Vec::new();
        loop {
            let id = sampler.choose(&mut scores, &self.read);
            *generated += 1;
            let ended = id == self.tokenizer.eos || id == self.tokenizer.end;
            if !ended {
                pending.extend_from_slice(self.tokenizer.piece(id));
            }
            let (n, matched) = visible(&pending, stops, ended || *generated == count);
            emit(output, &String::from_utf8_lossy(&pending[..n]))?;
            if matched || ended {
                return Ok("stop");
            }
            if *generated == count {
                return Ok("length");
            }
            pending.drain(..n);
            scores = self.advance(&[id])?;
        }
    }

    fn advance(&mut self, tokens: &[u32]) -> Result<Vec<f32>> {
        let sequence = self.sequence.as_mut().expect("set by resume");
        let scores = self.model.advance(sequence, tokens)?;
        self.read.extend_from_slice(tokens);
        Ok(scores)
    }
}

#[cfg(test)]
mod tests {
    use super::{kept, visible};

    #[test]
    fn stops_keep_split_utf8_and_never_leak_a_marker() {
        let markers: &[&[u8]] = &[b"STOP", b"END"];
        assert_eq!(visible(b"xST", markers, false), (1, false));
        assert_eq!(visible(b"ST", markers, true), (2, false));
        assert_eq!(visible(b"STill", markers, false), (5, false));
        assert_eq!(visible(b"xENDSTOP", markers, true), (1, true));
        let symbol = "☀".as_bytes();
        assert_eq!(visible(&symbol[..2], &[symbol], false), (0, false));
        assert_eq!(visible(symbol, &[symbol], false), (0, true));
    }

    #[test]
    fn a_text_continues_at_its_end_or_its_mark() {
        // The whole text comes back with more behind it.
        assert_eq!(kept(&[1, 2, 3, 4], 2, &[1, 2, 3, 4, 5]), 4);
        // The same prompt again. Its last token must be read once more.
        assert_eq!(kept(&[1, 2, 3], 2, &[1, 2, 3]), 2);
        // It differs after the mark, or exactly there.
        assert_eq!(kept(&[1, 2, 3, 4], 2, &[1, 2, 3, 9, 9]), 2);
        assert_eq!(kept(&[1, 2, 3, 4], 2, &[1, 2, 9]), 2);
        // It differs or ends before the mark.
        assert_eq!(kept(&[1, 2, 3, 4], 2, &[1, 9, 3, 4, 5]), 0);
        assert_eq!(kept(&[1, 2, 3, 4], 2, &[1, 2]), 0);
        assert_eq!(kept(&[], 0, &[1]), 0);
    }
}
