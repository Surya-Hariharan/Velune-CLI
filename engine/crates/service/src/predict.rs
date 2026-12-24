//! `velune-engine predict <file> --tokens=1,2,3`: continues a text given as token numbers.
//!
//! This is a tool to check and measure the engine. It has no tokenizer and always takes the best
//! next token.

use std::path::Path;
use std::time::Instant;

use artifacts::ModelFile;
#[cfg(feature = "gpu")]
use contracts::ErrorCode;
use contracts::{Context, EngineError, Result};
use executor::Model;
use kernels::top_k;
use planner::{Limits, Memory, plan_prompt};
use serde_json::{Value, json};

use crate::backend::Backend;

const SHOWN_CANDIDATES: usize = 10;

struct Options {
    tokens: Vec<u32>,
    count: usize,
    limits: Limits,
    gpu_mib: Option<u32>,
    threads: Option<usize>,
    prefetch: usize,
    shared: bool,
    /// Run the whole model as one graph on the GPU.
    graph: bool,
    placement: Option<executor::Placement>,
}

pub fn predict(path: &Path, args: &[&str]) -> Result<String> {
    let options = Options::read(args, false)?;
    let capacity = options.tokens.len().saturating_add(options.count);
    let runtime = Runtime::load(path, &options, false, capacity, options.tokens.len())?;
    runtime.generate(&options.tokens, options.count, true)
}

pub(crate) struct Runtime {
    pub(crate) model: Backend,
    pub(crate) tokenizer: Option<crate::tokenizer::Tokenizer>,
    device: Option<String>,
    staging: u64,
    available: u64,
    load_seconds: f64,
}

impl Runtime {
    pub fn server(path: &Path, args: &[&str], capacity: usize, chat: bool) -> Result<Self> {
        let options = Options::read(args, true)?;
        Self::load(path, &options, chat, capacity, capacity)
    }

    fn load(
        path: &Path,
        options: &Options,
        chat: bool,
        capacity: usize,
        prompt: usize,
    ) -> Result<Self> {
        crate::limit_threads(options.threads)?;
        let limits = options.limits;
        let shared = options.shared;
        let gpu_mib = options.gpu_mib;
        let started = Instant::now();
        let file = ModelFile::open(path)?;
        let spec = families::read_model(&file)?;

        let tokenizer = if chat {
            Some(crate::tokenizer::Tokenizer::read(
                &file.metadata,
                spec.vocabulary,
            )?)
        } else {
            None
        };
        let available = Memory::measure()?.available(&limits)?;
        #[cfg(feature = "gpu")]
        if options.graph
            && let Some(mib) = gpu_mib
        {
            let workload = planner::Workload {
                context: capacity as u64,
                tokens_per_step: prompt.clamp(1, 256) as u64,
                threads: rayon::current_num_threads() as u64,
            };
            match executor::Graph::load(&file, workload, u64::from(mib) << 20, limits) {
                Ok(graph) => {
                    return Ok(Self {
                        tokenizer,
                        available,
                        staging: 0,
                        device: Some(graph.device()),
                        model: Backend::Graph(graph),
                        load_seconds: started.elapsed().as_secs_f64(),
                    });
                }
                Err(error)
                    if matches!(error.code, ErrorCode::DoesNotFit | ErrorCode::Unsupported) =>
                {
                    eprintln!("The GPU graph is not used: {error}");
                }
                Err(error) => return Err(error),
            }
        }
        // Leave space for one queued batch and a submitted group, on top
        // of the general allocator margin. Never borrow the system reserve.
        #[cfg(feature = "gpu")]
        let staging = if gpu_mib.is_some() {
            2 * kernels::gpu::UPLOAD_BATCH
        } else {
            0
        };
        #[cfg(not(feature = "gpu"))]
        let staging = 0;
        let budget = plan_prompt(
            &spec,
            capacity as u64,
            prompt as u64,
            rayon::current_num_threads() as u64,
            available.saturating_sub(staging),
        )?;
        drop(spec);
        let model = Model::load(file, budget, limits)?;
        model.set_prefetch_depth(options.prefetch)?;
        model.set_placement(options.placement.unwrap_or_default());
        let device: Option<String> = match gpu_mib {
            #[cfg(feature = "gpu")]
            Some(mib) => Some(model.configure_gpu(u64::from(mib) << 20, shared)?),
            #[cfg(not(feature = "gpu"))]
            Some(_) => return Err(EngineError::unsupported("rebuild with --features gpu")),
            None if shared => {
                return Err(EngineError::invalid_request(
                    "--gpu-shared=on requires --gpu-mib",
                ));
            }
            None => None,
        };
        if device.is_some() && model.expert_stats().device_plan.initial.is_none() {
            eprintln!(
                "GPU memory telemetry unavailable for this adapter. Only the packed weight limit is enforced."
            );
        }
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

        Ok(Self {
            tokenizer,
            model: Backend::Layers(model),
            device,
            available,
            staging,
            load_seconds,
        })
    }

    pub fn ready(&self) -> Value {
        json!({
            "ready": true,
            "context": self.model.plan().workload.context,
            "threads": self.model.plan().workload.threads,
            "device_memory": device_memory(&self.model.expert_stats()),
            "device": self.device,
            "load_seconds": self.load_seconds
        })
    }

    pub fn generate(&self, tokens: &[u32], count: usize, inspect: bool) -> Result<String> {
        let model = &self.model;
        let memory = model.plan();
        let before = model.expert_stats();
        let capacity = tokens.len().saturating_add(count);
        if tokens.is_empty() {
            return Err(EngineError::invalid_request("empty prompt"));
        }
        let mut sequence = model.new_sequence(capacity)?;
        let started = Instant::now();
        let mut scores = Vec::new();
        for tokens in tokens.chunks(memory.workload.tokens_per_step as usize) {
            scores = model.advance(&mut sequence, tokens)?;
        }
        let prompt_seconds = started.elapsed().as_secs_f64();
        let after_prompt = model.expert_stats();

        let started = Instant::now();
        let mut generated = Vec::new();
        // The best candidates for each generated token, to see how close a decision was.
        let mut candidates = Vec::new();
        let mut decode_seconds = 0.0;
        // From one token to the next: the choice and the step, without the reports.
        let mut token_seconds = 0.0;
        for index in 0..count {
            let choice_start = Instant::now();
            let best = top_k(&scores, SHOWN_CANDIDATES);
            let next = best[0] as u32;
            let choice_seconds = choice_start.elapsed().as_secs_f64();
            generated.push(next);
            if inspect {
                candidates.push(best_candidates(&scores, best));
            }
            if index + 1 < count {
                let decode_start = Instant::now();
                scores = model.advance(&mut sequence, &[next])?;
                let step_seconds = decode_start.elapsed().as_secs_f64();
                decode_seconds += step_seconds;
                token_seconds += choice_seconds + step_seconds;
            }
        }
        let generate_seconds = started.elapsed().as_secs_f64();

        let experts = model.expert_stats();
        drop(sequence);

        let shortfall = memory
            .cache_shortfall()
            .saturating_sub(experts.device_budget);
        let result = json!({
            "candidates": candidates,
            "generated": generated,
            "device": self.device,
            "load_seconds": if inspect { self.load_seconds } else { 0.0 },
            "prompt_seconds": prompt_seconds,
            "generate_seconds": generate_seconds,
            "decode_seconds": decode_seconds,
            "token_seconds": token_seconds,
            "decode_steps": count.saturating_sub(1),
            "device_memory": device_memory(&experts),
            "phases": {
                "prompt":profile(&before,&after_prompt),
                "decode":profile(&after_prompt,&experts)
            },
            "memory": {
                "available": self.available,
                "planned": memory.total() + self.staging,
                "host_upload_reserve": self.staging,
                "tokens_per_step": memory.workload.tokens_per_step,
                "threads": memory.workload.threads,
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
                "hits": experts.hits - before.hits,
                "misses": experts.misses - before.misses,
                "bytes_read": experts.bytes_read - before.bytes_read,
                "read_seconds": (experts.read_time - before.read_time).as_secs_f64(),
                "evictions": experts.evictions - before.evictions,
                "prefetch_discards": experts.prefetch_discards - before.prefetch_discards,
                "prefetch_reads": experts.prefetch_reads - before.prefetch_reads,
                "prefetch_failures": experts.prefetch_failures - before.prefetch_failures,
                "prefetch_peak_since_load": experts.prefetch_peak,
                "prefetch_wait_seconds": (experts.prefetch_wait - before.prefetch_wait).as_secs_f64(),
                "peak_bytes": experts.peak_bytes,
                "pressure_trims": experts.pressure_trims - before.pressure_trims,
                "pressure_recoveries": experts.pressure_recoveries - before.pressure_recoveries,
                "shared_bytes":experts.shared_bytes,
                "shared_forwards":experts.shared_forwards-before.shared_forwards,
                "device_bytes": experts.device_bytes,
                "device_hits": experts.device_hits - before.device_hits,
                "device_submissions": experts.device_submissions - before.device_submissions,
                "device_evictions":experts.device_evictions-before.device_evictions,
                "device_uploads":experts.device_uploads-before.device_uploads,
                "device_forwards": experts.device_forwards - before.device_forwards,
                "device_slots": experts.device_slots,
                "device_budget": experts.device_budget,
                "device_fallbacks": experts.device_fallbacks - before.device_fallbacks,
                "resident_bytes": experts.resident_bytes,
                "limit_bytes": experts.limit_bytes,
            },
        });
        Ok(result.to_string())
    }
}

fn profile(a: &executor::ExpertStats, b: &executor::ExpertStats) -> Value {
    let hits = b.hits - a.hits;
    let gpu_hits = b.device_hits - a.device_hits;
    let misses = b.misses - a.misses;
    json!({
        "requests":hits+misses,
        "host_hits":hits-gpu_hits,
        "device_hits":gpu_hits,
        "misses":misses,
        "bytes_read":b.bytes_read-a.bytes_read,
        "read_seconds":(b.read_time-a.read_time).as_secs_f64(),
        "prefetch_wait_seconds":(b.prefetch_wait-a.prefetch_wait).as_secs_f64(),
        "cpu_expert_rows":b.cpu_expert_rows-a.cpu_expert_rows,
        "cpu_expert_seconds":(b.cpu_expert_time-a.cpu_expert_time).as_secs_f64(),
        "gpu_expert_rows":b.gpu_expert_rows-a.gpu_expert_rows,
        "device_evictions":b.device_evictions-a.device_evictions,
        "device_uploads":b.device_uploads-a.device_uploads,
        "device_submissions":b.device_submissions-a.device_submissions,
        "gpu_submissions":b.gpu.submissions-a.gpu.submissions,
        "upload_flushes":b.gpu.upload_flushes-a.gpu.upload_flushes,
        "gpu_buffer_creations":b.gpu.buffer_creations-a.gpu.buffer_creations,
        "gpu_weight_upload_bytes":b.gpu.weight_upload_bytes-a.gpu.weight_upload_bytes,
        "gpu_weight_upload_seconds":(b.gpu.weight_upload-a.gpu.weight_upload).as_secs_f64(),
        "gpu_activation_upload_bytes":b.gpu.activation_upload_bytes-a.gpu.activation_upload_bytes,
        "gpu_readback_bytes":b.gpu.readback_bytes-a.gpu.readback_bytes,
        "gpu_submit_seconds":(b.gpu.submit-a.gpu.submit).as_secs_f64(),
        "gpu_wait_seconds":(b.gpu.wait-a.gpu.wait).as_secs_f64(),
        "gpu_shader_seconds":(b.gpu.shaders-a.gpu.shaders).as_secs_f64(),
        "embed_seconds":(b.embed_time-a.embed_time).as_secs_f64(),
        "choice_seconds":(b.choice_time-a.choice_time).as_secs_f64(),
        "reader_wait_seconds":(b.reader_wait-a.reader_wait).as_secs_f64(),
        "reader_busy_seconds":(b.reader_busy-a.reader_busy).as_secs_f64()
    })
}

fn device_memory(stats: &executor::ExpertStats) -> Value {
    let plan = stats.device_plan;
    if plan.weights == 0 {
        return Value::Null;
    }
    json!({
        "weight_limit":plan.weights,
        "pending_weight_bytes":stats.gpu.pending_weight_bytes,
        "peak_pending_weight_bytes":stats.gpu.peak_pending_weight_bytes,
        "overhead_allowance":plan.allowance,
        "pooled_workspace_bytes":stats.pooled_bytes,
        "packed_bytes": stats.device_bytes+stats.shared_bytes,
        "total":plan.initial.map(|r|r.total),
        "reserve":plan.initial.map(|r|r.reserve()),
        "start_free":plan.initial.map(|r|r.free),
        "last_free":stats.device_free,
        "lowest_free":stats.device_free_low,
        "source":plan.initial.map(|_|"nvml-device-wide"),
        "allocator_allocated":stats.allocator_bytes.map(|a|a.0),
        "allocator_reserved":stats.allocator_bytes.map(|a|a.1),
        "bank_releases":stats.device_releases,
        "active":stats.device_budget>0,
    })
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
    fn read(args: &[&str], server: bool) -> Result<Self> {
        let mut options = Self {
            tokens: Vec::new(),
            count: 0,
            limits: Limits::default(),
            gpu_mib: None,
            threads: None,
            prefetch: 1,
            shared: false,
            graph: false,
            placement: None,
        };
        for arg in args {
            match arg.split_once('=') {
                Some(("--tokens", list)) if !server => {
                    options.tokens = list.split(',').map(number).collect::<Result<_>>()?;
                }
                Some(("--count", count)) if !server => options.count = number(count)?,
                Some(("--gpu-placement", mode)) => {
                    options.placement = Some(match mode {
                        "first" => executor::Placement::First,
                        "prompt" => executor::Placement::Prompt,
                        "adaptive" => executor::Placement::Adaptive,
                        "prompt-cpu" => executor::Placement::PromptCpu,
                        _ => {
                            return Err(EngineError::invalid_request(
                                "expected --gpu-placement=first, prompt, prompt-cpu or adaptive",
                            ));
                        }
                    });
                }
                Some(("--threads", n)) => options.threads = Some(number(n)?),
                Some(("--gpu-shared", "on")) => options.shared = true,
                Some(("--gpu-graph", "on")) => options.graph = true,
                Some(("--gpu-graph", "off")) => options.graph = false,
                Some(("--prefetch", value)) => {
                    options.prefetch = match value {
                        "off" => 0,
                        "on" | "1" => 1,
                        "2" | "3" | "4" => number(value)?,
                        _ => {
                            return Err(EngineError::invalid_request(
                                "expected --prefetch=off, on or 1..4",
                            ));
                        }
                    }
                }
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
        if options.placement.is_some() && options.gpu_mib.is_none() {
            return Err(EngineError::invalid_request(
                "--gpu-placement requires --gpu-mib",
            ));
        }
        if options.graph && options.gpu_mib.is_none() {
            return Err(EngineError::invalid_request(
                "--gpu-graph=on requires --gpu-mib",
            ));
        }
        if !server && options.tokens.is_empty() {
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
