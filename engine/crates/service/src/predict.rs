//! `velune-engine predict <file> --tokens=1,2,3`: continues a text given as token numbers.
//!
//! This is a tool to check and measure the engine. It has no tokenizer and always takes the best
//! next token.

use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::AtomicBool;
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
    prefetch: Option<usize>,
    graph: GraphMode,
    guarded: bool,
    laptop: bool,
    portable: bool,
}

/// Whether the whole model runs as one graph on the GPU.
#[derive(Clone, Copy, PartialEq)]
enum GraphMode {
    /// If this build, the card and the model allow it.
    Auto,
    On,
    Off,
}

pub fn predict(path: &Path, args: &[&str]) -> Result<String> {
    let options = Options::read(args, false)?;
    let capacity = options.tokens.len().saturating_add(options.count);
    let runtime = Runtime::load(path, &options, false, capacity, options.tokens.len())?;
    runtime.generate(&options.tokens, options.count, true, Arc::default())
}

pub(crate) struct Runtime {
    pub(crate) model: Backend,
    pub(crate) tokenizer: Option<crate::tokenizer::Tokenizer>,
    device: Option<String>,
    /// Why the model runs where it does.
    reason: String,
    available: u64,
    load_seconds: f64,
    laptop: bool,
    process_budget: Option<u64>,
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
        crate::limit_threads(options.threads, options.laptop)?;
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
        let memory = Memory::measure()?;
        memory.check_floor()?;
        let limits = if options.portable {
            memory.portable_limits(options.limits)?
        } else if options.laptop {
            memory.laptop_limits(options.limits)?
        } else {
            options.limits
        };
        let available = memory.available(&limits)?;
        #[cfg_attr(not(feature = "gpu"), allow(unused_mut))]
        let mut reason = match options.graph {
            GraphMode::Off => "--gpu-graph=off".to_owned(),
            _ => "this build has no GPU support".to_owned(),
        };
        #[cfg(feature = "gpu")]
        if options.graph != GraphMode::Off {
            let most = options.gpu_mib.map(|mib| u64::from(mib) << 20);
            let workload = planner::Workload {
                context: capacity as u64,
                tokens_per_step: prompt.max(1) as u64,
                threads: rayon::current_num_threads() as u64,
            };
            let graph = if options.portable {
                executor::Graph::load_portable(&file, workload, most, limits)
            } else if options.laptop {
                executor::Graph::load_laptop(&file, workload, most, limits)
            } else {
                executor::Graph::load_with_guard(&file, workload, most, limits, options.guarded)
            };
            match graph {
                Ok(graph) => {
                    let limit = graph.expert_stats().device_budget;
                    if most.is_some_and(|most| limit < most) {
                        eprintln!(
                            "The GPU has room for {} MiB of weights, less than --gpu-mib allows.",
                            limit >> 20
                        );
                    }
                    return Ok(Self {
                        tokenizer,
                        available,
                        device: Some(graph.device()),
                        laptop: options.laptop,
                        process_budget: limits.most,
                        reason: match options.graph {
                            _ if options.laptop => "guarded GPU placement".to_owned(),
                            GraphMode::On => "--gpu-graph=on".to_owned(),
                            _ => "the card and the model are suitable".to_owned(),
                        },
                        model: Backend::Graph(graph),
                        load_seconds: started.elapsed().as_secs_f64(),
                    });
                }
                Err(error)
                    if options.graph == GraphMode::Auto
                        && (error.code == ErrorCode::Unsupported
                            || (!options.laptop && error.code == ErrorCode::DoesNotFit)) =>
                {
                    eprintln!("The GPU graph is not used: {error}");
                    reason = error.to_string();
                }
                Err(error) => return Err(error),
            }
        }
        let budget = plan_prompt(
            &spec,
            capacity as u64,
            if options.laptop {
                prompt.min(32)
            } else {
                prompt
            } as u64,
            rayon::current_num_threads() as u64,
            available,
        )?;
        drop(spec);
        let model = if options.laptop {
            Model::load_guarded(file, budget, limits)?
        } else {
            Model::load(file, budget, limits)?
        };
        // Queue only confirmed router misses. The cache charges every pending buffer.
        let depth = if options.laptop {
            let readers = (rayon::current_num_threads() / 2).clamp(1, 3);
            options.prefetch.unwrap_or(readers).min(readers)
        } else {
            options.prefetch.unwrap_or(1)
        };
        model.set_prefetch_depth(depth)?;
        model.check_memory()?;
        let memory = model.plan();
        let shortfall = memory.cache_shortfall();
        if shortfall > 0 {
            eprintln!(
                "Heavy streaming likely: {:.1} MiB for experts, one token can use {:.1} MiB. Allow at least {} MiB more for reuse if your system has room.",
                memory.experts as f64 / 1048576.0,
                memory.expert_working_set as f64 / 1048576.0,
                shortfall.div_ceil(1 << 20)
            );
        }
        let load_seconds = started.elapsed().as_secs_f64();

        Ok(Self {
            tokenizer,
            model: Backend::Layers(model),
            device: None,
            laptop: options.laptop,
            process_budget: limits.most,
            reason,
            available,
            load_seconds,
        })
    }

    fn resources(&self) -> Value {
        let plan = self.model.plan();
        json!({
            "profile": if !self.laptop {"default"} else if self.device.is_some() {"laptop"} else {"cpu"},
            "load_guard": self.laptop,
            "tokens_per_step":plan.workload.tokens_per_step,
            "cache_shortfall_bytes":plan.cache_shortfall(),
            "threads": plan.workload.threads,
            "process_budget_bytes": self.process_budget,
            "planned_host_bytes": plan.total(),
            "host_expert_bytes": plan.experts,
            "placement": if self.device.is_none() {"cpu"} else if plan.experts == 0 {"gpu"} else {"hybrid"},
        })
    }

    pub fn guarded(&self) -> bool {
        self.laptop || self.model.expert_stats().peak_gpu_c.is_some()
    }

    pub fn ready(&self) -> Value {
        json!({
            "ready": true,
            "resources":self.resources(),
            "context": self.model.plan().workload.context,
            "threads": self.model.plan().workload.threads,
            "device_memory": device_memory(&self.model.expert_stats()),
            "device": self.device,
            "mode": if self.device.is_some() { "gpu-graph" } else { "processor" },
            "mode_reason": self.reason,
            "load_seconds": self.load_seconds
        })
    }

    pub fn generate(
        &self,
        tokens: &[u32],
        count: usize,
        inspect: bool,
        stop: Arc<AtomicBool>,
    ) -> Result<String> {
        let model = &self.model;
        let memory = model.plan();
        let before = model.expert_stats();
        let capacity = tokens.len().saturating_add(count);
        if tokens.is_empty() {
            return Err(EngineError::invalid_request("empty prompt"));
        }
        let mut sequence = model.new_sequence(capacity)?;
        sequence.stop_on(stop);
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

        let result = json!({
            "candidates": candidates,
            "generated": generated,
            "resources":self.resources(),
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
                "planned": memory.total(),
                "tokens_per_step": memory.workload.tokens_per_step,
                "threads": memory.workload.threads,
                "weights": memory.weights,
                "history": memory.history,
                "working": memory.working,
                "margin": memory.margin,
                "experts": memory.experts,
                "expert_working_set": memory.expert_working_set,
                "cache_shortfall": memory.cache_shortfall(),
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
                "device_bytes": experts.device_bytes,
                "device_hits": experts.device_hits - before.device_hits,
                "device_submissions": experts.device_submissions - before.device_submissions,
                "device_evictions":experts.device_evictions-before.device_evictions,
                "device_uploads":experts.device_uploads-before.device_uploads,
                "device_slots": experts.device_slots,
                "device_budget": experts.device_budget,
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
        "reused_buffer_bytes":b.reused_bytes-a.reused_bytes,
        "cpu_expert_rows":b.cpu_expert_rows-a.cpu_expert_rows,
        "cpu_expert_seconds":(b.cpu_expert_time-a.cpu_expert_time).as_secs_f64(),
        "gpu_expert_rows":b.gpu_expert_rows-a.gpu_expert_rows,
        "device_evictions":b.device_evictions-a.device_evictions,
        "device_uploads":b.device_uploads-a.device_uploads,
        "device_submissions":b.device_submissions-a.device_submissions,
        "gpu_weight_upload_seconds":(b.gpu.weight_upload-a.gpu.weight_upload).as_secs_f64(),
        "gpu_submit_seconds":(b.gpu.submit-a.gpu.submit).as_secs_f64(),
        "gpu_wait_seconds":(b.gpu.wait-a.gpu.wait).as_secs_f64(),
        "pacing_seconds": (b.pacing_time-a.pacing_time).as_secs_f64(),
        "cooling_holds": b.cooling_holds-a.cooling_holds,
        "cooling_seconds": (b.cooling_time-a.cooling_time).as_secs_f64(),
        "gpu_readbacks": b.gpu.readbacks-a.gpu.readbacks,
        "gpu_download_bytes": b.gpu.download_bytes-a.gpu.download_bytes,
        "gpu_write_bytes": b.gpu.write_bytes-a.gpu.write_bytes,
        "gpu_write_seconds": (b.gpu.write_time-a.gpu.write_time).as_secs_f64(),
        "gpu_copy_out_seconds": (b.gpu.copy_time-a.gpu.copy_time).as_secs_f64(),
        "gpu_stages": b.gpu.detailed.then(|| json!({
            "download_seconds": (b.gpu.download_time-a.gpu.download_time).as_secs_f64(),
            "matrix_seconds": (b.gpu.matrix-a.gpu.matrix).as_secs_f64(),
            "attention_seconds": (b.gpu.attention-a.gpu.attention).as_secs_f64(),
            "routing_seconds": (b.gpu.routing-a.gpu.routing).as_secs_f64(),
            "other_seconds": (b.gpu.other-a.gpu.other).as_secs_f64(),
        })),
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
        "overhead_allowance":plan.allowance,
        "guard_enabled":stats.peak_gpu_c.is_some(),
        "peak_gpu_c":stats.peak_gpu_c,
        "load_holds":stats.load_holds,
        "load_hold_seconds":stats.load_hold_time.as_secs_f64(),
        "packed_bytes":stats.device_bytes,
        "buffer_bytes":stats.device_buffers,
        "non_weight_buffer_bytes":stats.device_buffers.saturating_sub(stats.device_bytes),
        "total":plan.initial.map(|r|r.total),
        "reserve":plan.initial.map(|r|r.reserve()),
        "start_free":plan.initial.map(|r|r.free),
        "last_free":stats.device_free,
        "lowest_free":stats.device_free_low,
        "source":stats.device_source,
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
            prefetch: None,
            graph: GraphMode::Auto,
            guarded: false,
            laptop: false,
            portable: false,
        };
        let mut profile = None;
        for arg in args {
            match arg.split_once('=') {
                Some(("--tokens", list)) if !server => {
                    options.tokens = list.split(',').map(number).collect::<Result<_>>()?;
                }
                Some(("--count", count)) if !server => options.count = number(count)?,
                Some(("--profile", p @ ("laptop" | "portable" | "cpu"))) => {
                    if profile.replace(p).is_some() {
                        return Err(EngineError::invalid_request("duplicate profile"));
                    }
                    options.laptop = true;
                }
                Some(("--threads", n)) => options.threads = Some(number(n)?),
                Some(("--gpu-guard", "on")) => options.guarded = true,
                Some(("--gpu-guard", "off")) => options.guarded = false,
                Some(("--gpu-graph", "auto")) => options.graph = GraphMode::Auto,
                Some(("--gpu-graph", "on")) => options.graph = GraphMode::On,
                Some(("--gpu-graph", "off")) => options.graph = GraphMode::Off,
                Some(("--prefetch", value)) => {
                    options.prefetch = Some(match value {
                        "off" => 0,
                        "on" | "1" => 1,
                        "2" | "3" | "4" => number(value)?,
                        _ => {
                            return Err(EngineError::invalid_request(
                                "expected --prefetch=off, on or 1..4",
                            ));
                        }
                    });
                }
                Some(("--gpu-mib", mib)) => options.gpu_mib = Some(number(mib)?),
                Some(("--memory-mib", mib)) => {
                    options.limits.most = Some(u64::from(number::<u32>(mib)?) << 20);
                }
                Some(("--reserve-percent", percent)) => {
                    options.limits.reserve_percent = Some(number(percent)?);
                }
                _ => {
                    return Err(EngineError::invalid_request(format!(
                        "option {arg} is not known"
                    )));
                }
            }
        }
        if matches!(profile, Some("cpu" | "portable")) {
            options.portable = true;
            if args.iter().any(|arg| {
                matches!(
                    *arg,
                    "--gpu-guard=off" | "--gpu-guard=on" | "--gpu-graph=on"
                )
            }) {
                return Err(EngineError::invalid_request(
                    "portable and cpu profiles manage their own guards",
                ));
            }
            if profile == Some("cpu") {
                options.graph = GraphMode::Off;
            }
        } else if options.laptop {
            if args
                .iter()
                .any(|arg| matches!(*arg, "--gpu-graph=off" | "--gpu-guard=off"))
            {
                return Err(EngineError::invalid_request(
                    "--profile=laptop requires GPU graph and guard",
                ));
            }
            options.graph = GraphMode::On;
            options.guarded = true;
        }
        if options.guarded && options.graph != GraphMode::On {
            return Err(EngineError::invalid_request(
                "--gpu-guard=on requires --gpu-graph=on",
            ));
        }
        if options.gpu_mib.is_some() && options.graph == GraphMode::Off {
            return Err(EngineError::invalid_request(
                "--gpu-mib cannot be used with --gpu-graph=off",
            ));
        }
        if options.graph == GraphMode::On && !cfg!(feature = "gpu") {
            return Err(EngineError::unsupported("rebuild with --features gpu"));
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
