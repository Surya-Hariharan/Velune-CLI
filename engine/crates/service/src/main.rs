//! The `velune-engine` program. This file only reads the command line and prints results.

mod backend;
mod chat;
mod inspect;
mod predict;
mod sampling;
mod serve;
mod tokenizer;

use std::path::Path;
use std::process::ExitCode;

use contracts::{EngineError, Result};
use serde_json::json;

const USAGE: &str = "\
Usage: velune-engine <command>

Commands:
  system --json     Report host memory, CPU capacity and Vulkan adapter candidates
  version --json    Print the version and what this build can do
  inspect <file>    Print what a GGUF model file contains
  serve-chat <file> --context=<n> [memory and GPU options]
                    Stream greedy or sampled LFM2 text responses on private JSON lines.
                    --profile=portable chooses guarded GPU or guarded CPU streaming.
                    --profile=cpu forces guarded CPU streaming.
                    --profile=laptop requires a monitored GPU, limits Rayon workers to a third
                    (at most 6) and budgets up to 2688 MiB of process RAM.
                    Pauses at 67 C or high system load and stops at 73 C.
                    Also available for serve-tokens and predict.
  serve-tokens <file> --context=<n> [memory and GPU options]
                    Serve a sequence of JSON requests on private standard input and output.
  predict <file> --tokens=1,2,3 [--count=<n>] [--memory-mib=<n>] [--reserve-percent=<n>] [--threads=<n>] [--prefetch=off|on|1..4] [--gpu-graph=auto|on|off] [--gpu-guard=on|off] [--gpu-mib=<n>]
                    Continue a text given as token numbers, to check and measure the engine.
                    It budgets --memory-mib for the process and checks the system memory
                    reserve periodically (default 15 percent, and at least 3 GiB).
                    --gpu-guard=on requires --gpu-graph=on. Pause at 70 C and stop at 75 C.
                    --gpu-graph runs the whole model on the GPU, with as many experts as fit
                    there. --gpu-mib can lower the memory for its weights. The processor runs
                    the other experts from RAM, within --memory-mib. The default is auto: a
                    build with GPU support uses the graph if the card and the model are
                    suitable, and the processor otherwise. With on, that is an error.";

/// What this build can do. Velune trusts this list, so a name is added only when the feature works.
const CAPABILITIES: &[&str] = &[
    "serve-tokens",
    "serve-chat",
    "guarded-cpu",
    "choices",
    #[cfg(feature = "gpu")]
    "gpu-experts",
];

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    match run(&args) {
        Ok(output) => {
            if !output.is_empty() {
                println!("{output}");
            }
            ExitCode::SUCCESS
        }
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}

fn run(args: &[&str]) -> Result<String> {
    match args {
        ["help" | "-h" | "--help"]
        | [
            "version" | "system" | "inspect" | "serve-chat" | "serve-tokens" | "predict",
            "-h" | "--help",
        ] => Ok(USAGE.to_owned()),
        ["--version" | "-V"] => Ok(format!("velune-engine {}", env!("CARGO_PKG_VERSION"))),
        ["version", "--json"] => Ok(version()),
        ["system", "--json"] => {
            let memory = planner::Memory::measure()?;
            let threads = std::thread::available_parallelism()?.get();
            #[cfg(feature = "gpu")]
            let adapters = kernels::gpu::resident::Compute::inventory();
            #[cfg(not(feature = "gpu"))]
            let adapters: Vec<(String, bool)> = Vec::new();
            Ok(json!({
                "os":std::env::consts::OS,"arch":std::env::consts::ARCH,
                "logical_cpus":threads,"guarded_threads":worker_count(None,threads,true)?,
                "ram_bytes":memory.total,"available_bytes":memory.free,
                "guarded_budget_bytes":memory.portable_limits(Default::default()).ok().and_then(|limits|limits.most),
                "gpu_build":cfg!(feature="gpu"),
                "vulkan":adapters.into_iter().map(|(name,candidate)|json!({"name":name,"candidate":candidate})).collect::<Vec<_>>()
            }).to_string())
        }
        ["inspect", file] => inspect::inspect(Path::new(file)),
        ["serve-chat" | "serve-tokens", file, options @ ..] => {
            serve::run(Path::new(file), options, args[0] == "serve-chat")?;
            Ok(String::new())
        }
        ["predict", file, options @ ..] => predict::predict(Path::new(file), options),
        _ => Err(EngineError::invalid_request(format!(
            "unknown command\n\n{USAGE}"
        ))),
    }
}

/// Default to leaving one logical processor for other work.
fn worker_count(requested: Option<usize>, available: usize, laptop: bool) -> Result<usize> {
    let threads = requested.unwrap_or_else(|| available.saturating_sub(1).max(1));
    if !(1..=available).contains(&threads) {
        return Err(EngineError::invalid_request(format!(
            "--threads must be between 1 and {available}"
        )));
    }
    if laptop {
        Ok(threads.min((available / 3).clamp(1, 6)))
    } else {
        Ok(threads)
    }
}

fn limit_threads(requested: Option<usize>, laptop: bool) -> Result<()> {
    let threads = worker_count(
        requested,
        std::thread::available_parallelism()?.get(),
        laptop,
    )?;
    rayon::ThreadPoolBuilder::new()
        .num_threads(threads)
        .build_global()
        .map_err(|error| EngineError::invalid_request(error.to_string()))
}

fn version() -> String {
    json!({
        "version": env!("CARGO_PKG_VERSION"),
        "api_version": 2,
        "capabilities": CAPABILITIES,
    })
    .to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn worker_count_respects_available_parallelism() {
        assert_eq!(worker_count(None, 1, false).unwrap(), 1);
        assert_eq!(worker_count(None, 20, false).unwrap(), 19);
        assert_eq!(worker_count(Some(4), 20, false).unwrap(), 4);
        assert!(worker_count(Some(0), 20, false).is_err());
        assert!(worker_count(Some(21), 20, false).is_err());
    }

    #[test]
    fn laptop_threads_leave_capacity_for_other_work() {
        assert_eq!(worker_count(None, 1, true).unwrap(), 1);
        assert_eq!(worker_count(None, 9, true).unwrap(), 3);
        assert_eq!(worker_count(None, 32, true).unwrap(), 6);
        assert_eq!(worker_count(Some(2), 20, true).unwrap(), 2);
        assert_eq!(worker_count(Some(12), 20, true).unwrap(), 6);
        assert!(worker_count(Some(0), 20, true).is_err());
    }

    #[test]
    fn version_is_one_line_of_json() {
        let output = run(&["version", "--json"]).unwrap();
        assert!(!output.contains('\n'));
        let value: serde_json::Value = serde_json::from_str(&output).unwrap();
        assert_eq!(value["api_version"], 2);
    }

    #[test]
    fn help_does_not_open_a_model_or_start_a_worker() {
        assert_eq!(run(&["--help"]).unwrap(), USAGE);
        for cmd in [
            "version",
            "system",
            "inspect",
            "serve-chat",
            "serve-tokens",
            "predict",
        ] {
            assert_eq!(run(&[cmd, "--help"]).unwrap(), USAGE);
        }
        assert!(
            run(&["--version"])
                .unwrap()
                .contains(env!("CARGO_PKG_VERSION"))
        );
    }

    #[test]
    fn unknown_commands_show_the_usage() {
        let error = run(&["fly"]).unwrap_err();
        assert!(error.message.contains("Usage: velune-engine"));
    }
}
