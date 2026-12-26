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

fn prompt(tokenizer: &Tokenizer, request: &Value, capacity: usize) -> Result<(Vec<u32>, usize)> {
    let messages = request["messages"]
        .as_array()
        .filter(|m| (1..=1024).contains(&m.len()))
        .ok_or_else(invalid)?;
    let mut tokens = vec![tokenizer.bos];
    let mut prefix = 0;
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
        if role == "system" {
            prefix = tokens.len();
        }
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
    Ok((tokens, prefix))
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
                    | "choices"
            )
        }) {
            return Err(invalid());
        }
        let mut sampler = Sampler::parse(&request)?;
        let stops = stops(&request)?;
        let capacity = self.model.plan().workload.context as usize;
        let (tokens, prefix) = prompt(self.tokenizer, &request, capacity)?;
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
        if let Some(options) = request.get("choices") {
            let list = options
                .as_array()
                .filter(|v| !v.is_empty() && v.len() <= 128 && stops.is_empty())
                .ok_or_else(invalid)?;
            let mut bytes = 0;
            for item in list {
                let text = item
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .ok_or_else(invalid)?;
                bytes += text.len();
                if bytes > 65536 {
                    return Err(invalid());
                }
                let mut ids = Vec::new();
                self.tokenizer.encode(text, &mut ids)?;
                if ids.is_empty()
                    || ids
                        .iter()
                        .any(|&i| i == self.tokenizer.end || i == self.tokenizer.eos)
                    || !ids
                        .iter()
                        .flat_map(|&i| self.tokenizer.piece(i))
                        .copied()
                        .eq(text.bytes())
                {
                    return Err(invalid());
                }
                // Dropping a longer valid call could silently force a different tool.
                if ids.len() > count {
                    return Err(EngineError::invalid_request(
                        "max_tokens must fit every choice",
                    ));
                }
                sampler.choices.push(ids);
            }
        }
        let reused = self.resume(&tokens, stop)?;
        let mut generated = 0;
        let reason = match self.generate(
            (&tokens, prefix),
            count,
            &mut generated,
            output,
            sampler,
            &stops,
        ) {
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
        let turn = kept(&self.read, mark.unwrap_or(0), prompt);
        let prefix = self.sequence.as_ref().map_or(0, Sequence::prefix);
        let reuse_prefix = turn == 0
            && prefix > 0
            && prefix < prompt.len()
            && self.read.get(..prefix) == Some(&prompt[..prefix]);
        let kept = if reuse_prefix { prefix } else { turn };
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
            if reuse_prefix {
                self.model.prefix(&mut sequence, true)?;
            } else {
                self.model.rewind(&mut sequence)?;
            }
        }
        sequence.stop_on(stop);
        self.sequence = Some(sequence);
        Ok(kept)
    }

    fn generate(
        &mut self,
        (prompt, prefix): (&[u32], usize),
        count: usize,
        generated: &mut usize,
        output: &mut impl Write,
        mut sampler: Sampler,
        stops: &[&[u8]],
    ) -> Result<&'static str> {
        let (before, last) = prompt.split_at(prompt.len() - 1);
        if prefix > self.read.len() {
            for step in before[self.read.len()..prefix]
                .chunks(self.model.plan().workload.tokens_per_step as usize)
            {
                self.advance(step)?;
            }
            if let Some(sequence) = &mut self.sequence {
                self.model.prefix(sequence, false)?;
            }
        }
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
        if !sampler.choices.is_empty() {
            return self.choose_text(&mut sampler, scores, generated, output);
        }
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

    /// Score only branches. Forced spans are ordinary batched prompt steps,
    /// and the client sees a complete valid choice or nothing.
    fn choose_text(
        &mut self,
        sampler: &mut Sampler,
        mut scores: Vec<f32>,
        generated: &mut usize,
        output: &mut impl Write,
    ) -> Result<&'static str> {
        let mut paths = std::mem::take(&mut sampler.choices);
        let end = self.tokenizer.end;
        let mut pos = 0;
        loop {
            let mut allowed: Vec<_> = paths
                .iter()
                .map(|p| p.get(pos).copied().unwrap_or(end))
                .collect();
            allowed.sort_unstable();
            allowed.dedup();
            let token = if allowed.len() == 1 {
                allowed[0]
            } else {
                sampler.constrained(&mut scores, &self.read, &allowed)
            };
            paths.retain(|p| p.get(pos).copied().unwrap_or(end) == token);
            let path = paths.first().ok_or_else(invalid)?;
            if token == end || paths.len() == 1 {
                *generated = path.len();
                let bytes: Vec<_> = path
                    .iter()
                    .flat_map(|&id| self.tokenizer.piece(id))
                    .copied()
                    .collect();
                emit(output, std::str::from_utf8(&bytes).map_err(|_| invalid())?)?;
                return Ok("stop");
            }
            let start = pos;
            pos += 1;
            while pos < path.len() && paths.iter().all(|p| p.get(pos) == path.get(pos)) {
                pos += 1;
            }
            for step in path[start..pos].chunks(self.model.plan().workload.tokens_per_step as usize)
            {
                scores = self.advance(step)?;
            }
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
