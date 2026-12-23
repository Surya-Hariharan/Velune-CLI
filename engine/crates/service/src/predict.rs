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
use planner::{Limits, Memory, plan_prompt};
use serde_json::{Value, json};

const SHOWN_CANDIDATES: usize = 10;

struct Options {
    tokens: Vec<u32>,
    count: usize,
    limits: Limits,
    gpu_mib: Option<u32>,
}

pub fn predict(path: &Path, args: &[&str]) -> Result<String> {
    let options = Options::read(args)?;
    let started = Instant::now();
    let file = ModelFile::open(path)?;
    let spec = families::read_model(&file)?;
    let capacity = options.tokens.len().saturating_add(options.count);

    let available = Memory::measure()?.available(&options.limits)?;
    let budget = plan_prompt(
        &spec,
        capacity as u64,
        options.tokens.len() as u64,
        rayon::current_num_threads() as u64,
        available,
    )?;
    drop(spec);
    let model = Model::load(file, budget, options.limits)?;
    let device: Option<String> = match options.gpu_mib {
        #[cfg(feature = "gpu")]
        Some(mib) => Some(model.enable_gpu(u64::from(mib) << 20)?),
        #[cfg(not(feature = "gpu"))]
        Some(_) => return Err(EngineError::unsupported("rebuild with --features gpu")),
        None => None,
    };
    let memory = model.plan();
    let shortfall = memory
        .cache_shortfall()
        .saturating_sub(model.expert_stats().device_budget);
    if shortfall > 0 {
        eprintln!(
            "Heavy streaming likely: expert budgets total {:.1} MiB, one token can use {:.1} MiB. Allow at least {} MiB more for reuse if your system has room.",
            (memory.experts + model.expert_stats().device_budget) as f64 / 1048576.0,
            memory.expert_working_set as f64 / 1048576.0,
            shortfall.div_ceil(1 << 20)
        );
    }
    let load_seconds = started.elapsed().as_secs_f64();

    let mut sequence = model.new_sequence(capacity)?;
    let started = Instant::now();
    let mut scores = Vec::new();
    for tokens in options
        .tokens
        .chunks(memory.workload.tokens_per_step as usize)
    {
        scores = model.advance(&mut sequence, tokens, &mut ())?;
    }
    let prompt_seconds = started.elapsed().as_secs_f64();

    let started = Instant::now();
    let mut generated = Vec::new();
    // The best candidates for each generated token, to see how close a decision was.
    let mut candidates = Vec::new();
    let mut decode_seconds = 0.0;
    for index in 0..options.count {
        let best = top_k(&scores, SHOWN_CANDIDATES);
        let next = best[0] as u32;
        generated.push(next);
        candidates.push(best_candidates(&scores, best));
        if index + 1 < options.count {
            let decode_start = Instant::now();
            scores = model.advance(&mut sequence, &[next], &mut ())?;
            decode_seconds += decode_start.elapsed().as_secs_f64();
        }
    }
    let generate_seconds = started.elapsed().as_secs_f64();

    let experts = model.expert_stats();
    drop(sequence);
    drop(model);
    let result = json!({
        "candidates": candidates,
        "generated": generated,
        "device":device,
        "load_seconds": load_seconds,
        "prompt_seconds": prompt_seconds,
        "generate_seconds": generate_seconds,
        "decode_seconds": decode_seconds,
        "decode_steps": options.count.saturating_sub(1),
        "memory": {
            "available": available,
            "planned": memory.total(),
            "tokens_per_step": memory.workload.tokens_per_step,
            "weights": memory.weights,
            "history": memory.history,
            "working": memory.working,
            "margin": memory.margin,
            "experts": memory.experts,
            "expert_working_set": memory.expert_working_set,
            "cache_shortfall": memory.cache_shortfall(),
            "combined_shortfall": shortfall,
        },
        "experts": {
            "hits": experts.hits,
            "misses": experts.misses,
            "bytes_read": experts.bytes_read,
            "read_seconds": experts.read_time.as_secs_f64(),
            "peak_bytes": experts.peak_bytes,
            "pressure_trims": experts.pressure_trims,
            "pressure_recoveries": experts.pressure_recoveries,
            "device_bytes": experts.device_bytes,
            "device_hits": experts.device_hits,
            "device_forwards": experts.device_forwards,
            "device_slots": experts.device_slots,
            "device_budget": experts.device_budget,
            "device_fallbacks": experts.device_fallbacks,
            "resident_bytes": experts.resident_bytes,
            "limit_bytes": experts.limit_bytes,
        },
    });
    Ok(result.to_string())
}

/// The most likely next tokens, with the natural logarithm of their probability.
fn best_candidates(scores: &[f32], best: Vec<usize>) -> Vec<Value> {
    let largest = scores[best[0]];
    let sum: f64 = scores.iter().map(|s| f64::from(s - largest).exp()).sum();
    best.into_iter()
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
            limits: Limits::default(),
            gpu_mib: None,
        };
        for arg in args {
            match arg.split_once('=') {
                Some(("--tokens", list)) => {
                    options.tokens = list.split(',').map(number).collect::<Result<_>>()?;
                }
                Some(("--count", count)) => options.count = number(count)?,
                Some(("--gpu-mib", mib)) => options.gpu_mib = Some(number(mib)?),
                Some(("--memory-mib", mib)) => {
                    options.limits.most = Some(u64::from(number::<u32>(mib)?) << 20);
                }
                Some(("--reserve-percent", percent)) => {
                    options.limits.reserve_percent = number(percent)?;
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
