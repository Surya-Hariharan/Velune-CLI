//! `velune-engine predict <file> --tokens=1,2,3`: continues a text given as token numbers.
//!
//! This is a tool to check and measure the engine. It has no tokenizer and always takes the best
//! next token.

use std::path::Path;
use std::time::Instant;

use artifacts::ModelFile;
use contracts::{Context, EngineError, Result};
use executor::Model;
use kernels::top_k;
use serde_json::{Value, json};

/// Tokens the model reads in one step. More at once is faster but needs more memory.
const TOKENS_PER_STEP: usize = 64;
const SHOWN_CANDIDATES: usize = 10;
const DEFAULT_EXPERT_MIB: u64 = 1024;

struct Options {
    tokens: Vec<u32>,
    count: usize,
    expert_memory: u64,
}

pub fn predict(path: &Path, args: &[&str]) -> Result<String> {
    let options = Options::read(args)?;
    let started = Instant::now();
    let file = ModelFile::open(path)?;
    let spec = families::read_model(&file)?;
    let model = Model::load(file, spec, options.expert_memory)?;
    let load_seconds = started.elapsed().as_secs_f64();

    let mut sequence = model.new_sequence(options.tokens.len() + options.count)?;
    let started = Instant::now();
    let mut scores = Vec::new();
    for tokens in options.tokens.chunks(TOKENS_PER_STEP) {
        scores = model.advance(&mut sequence, tokens, &mut ())?;
    }
    let prompt_seconds = started.elapsed().as_secs_f64();

    let started = Instant::now();
    let mut generated = Vec::new();
    // The best candidates for each generated token, to see how close a decision was.
    let mut candidates = Vec::new();
    for _ in 0..options.count {
        let next = top_k(&scores, 1)[0] as u32;
        generated.push(next);
        candidates.push(best_candidates(&scores));
        scores = model.advance(&mut sequence, &[next], &mut ())?;
    }
    let generate_seconds = started.elapsed().as_secs_f64();

    let experts = model.expert_stats();
    let result = json!({
        "candidates": candidates,
        "generated": generated,
        "load_seconds": load_seconds,
        "prompt_seconds": prompt_seconds,
        "generate_seconds": generate_seconds,
        "experts": {
            "hits": experts.hits,
            "misses": experts.misses,
            "bytes_read": experts.bytes_read,
            "read_seconds": experts.read_time.as_secs_f64(),
            "peak_bytes": experts.peak_bytes,
        },
    });
    Ok(result.to_string())
}

/// The most likely next tokens, with the natural logarithm of their probability.
fn best_candidates(scores: &[f32]) -> Vec<Value> {
    let largest = scores.iter().copied().fold(f32::NEG_INFINITY, f32::max);
    let sum: f64 = scores.iter().map(|s| f64::from(s - largest).exp()).sum();
    top_k(scores, SHOWN_CANDIDATES)
        .into_iter()
        .map(|token| {
            let log_probability = f64::from(scores[token] - largest) - sum.ln();
            json!({"token": token, "log_probability": log_probability})
        })
        .collect()
}

impl Options {
    fn read(args: &[&str]) -> Result<Self> {
        let mut options = Self {
            tokens: Vec::new(),
            count: 0,
            expert_memory: DEFAULT_EXPERT_MIB << 20,
        };
        for arg in args {
            match arg.split_once('=') {
                Some(("--tokens", list)) => {
                    options.tokens = list.split(',').map(number).collect::<Result<_>>()?;
                }
                Some(("--count", count)) => options.count = number(count)?,
                Some(("--expert-mib", mib)) => {
                    options.expert_memory = u64::from(number::<u32>(mib)?) << 20;
                }
                _ => {
                    return Err(EngineError::invalid_request(format!(
                        "option {arg} is not known"
                    )));
                }
            }
        }
        if options.tokens.is_empty() {
            return Err(EngineError::invalid_request("--tokens=1,2,3 is missing"));
        }
        Ok(options)
    }
}

fn number<T: std::str::FromStr>(text: &str) -> Result<T> {
    text.trim()
        .parse()
        .map_err(|_| EngineError::invalid_request("not a whole number"))
        .at(format_args!("{text:?}"))
}
