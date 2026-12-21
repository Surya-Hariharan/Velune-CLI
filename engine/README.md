# Velune engine

The local inference engine behind Velune's `velune-engine` provider. It runs GGUF models on this computer and can run
mixture-of-experts models larger than the GPU's memory: the parts every token needs stay on the GPU, and the experts
are streamed from RAM and the SSD.

Velune starts it as a separate program and talks to it over a loopback HTTP connection with a random token.

| Folder | What it holds |
|---|---|
| `core/` | Model families, execution planning, expert streaming, scheduling, chat templates and GPU/CPU kernels |
| `service/` | The `velune-engine` server, its HTTP API, model storage and downloads, and the catalog tool |
| `seismic/`, `seismic-std/` | Seismic, the kernel language: its compiler, runtime and CUDA, Vulkan, Metal and CPU backends |
| `solver/` | The optimiser the Seismic compiler uses |
| `ggml/` | Tables for reading GGML-quantised weights |
| `catalog/` | The list of recommended models and the exact files they resolve to |
| `docs/` | Design documents; start with [docs/overview.md](docs/overview.md) |

## Build

Use the repository's Python environment, the Rust toolchain in `engine/rust-toolchain.toml`,
Visual Studio C++ build tools and the Windows SDK. The first build needs internet access for
Rust dependencies, pinned catalog metadata and headers, and the checksum-verified NVIDIA runtime.
Allow several GB outside the checkout. Run from the repository root on Windows x64.

```powershell
.venv\Scripts\python.exe scripts\build_engine.py --jobs 2
```

For a RAM-constrained Windows build, add both `--build-limit-mib` and
`--build-reserve-mib` and use `--jobs 1`. For example, limits of 2900 and
4250 require 7150 MiB available before each Cargo invocation. During compilation
the builder samples combined Cargo and child RSS and available system RAM
roughly every 100 ms. It stops the observed process tree if either budget
is breached. Brief peaks can exceed these thresholds. Shared pages may be
counted more than once. These optional checks cover Cargo only. Staging,
startup checks and inference have separate resource requirements.

The builder uses the same engine directory as the CLI. Set `VELUNE_ENGINE_DIR` in both
processes to change it. `--output DIR` overrides the builder only. Use `--work-dir DIR`
to reuse an earlier build's target, downloads and catalog caches. Run the same command
again to resume an interrupted build. Close any running engine before replacing it.

The builder checks the staged release identity, starts the private server, checks health
and hardware access with and without authentication, then stops it before installing.
Startup can probe the GPU. It sends no generation request. A startup failure leaves the
previous installation in place and copies any server log to `build-smoke.log`.

## Use an existing Ollama model

Use `/connect ollama D:\Ollama` in Velune if that directory contains your `blobs` and
`manifests` folders. Substitute your own store root. Select a local mixture-of-experts
model with `/model`. The picker checks the exact file and reports whether Velune or
Ollama was selected. The engine loads the weights on the first prompt. Selection and
the startup check alone do not measure GPU memory or generation performance.

## Resource profiles

Run `velune models resources --profile balanced` to preview the budget. Add
`--save` to enable it for this engine home. Velune stores the settings in
`resources.json` alongside `installation/`. Only settings are saved. The launcher
recalculates budgets from current available memory on every server start.
Without that file the engine retains its original defaults.

| Profile | Default reserve per memory store | Concurrent engine requests |
|---|---:|---:|
| eco | 25% of total | 1 |
| balanced | 15% of total | 2 |
| performance | 10% of total | Provider limit |

For host RAM and each NVIDIA GPU with telemetry, the budget is the smaller of
the configured maximum and currently available bytes minus the reserve. A budget
below 512 MiB blocks launch. Integrated GPUs share the host budget. NVIDIA cards
are identified separately by physical UUID. Install the optional `nvml` extra
with `python -m pip install -e ".[nvml]"` from this checkout. Without NVML,
set `--vram-limit-mib` for discrete GPUs. That fixed limit applies per card.
The launcher checks the native server's reported limits after startup, before
returning the connection. Discovery and calibration may run during startup.
These limits apply to engine-managed allocations. Other applications, driver
allocations and OS caches can affect total usage.

For example, preview a conservative laptop configuration with this command.

```sh
velune models resources --profile eco --ram-limit-mib 3072 --ram-reserve-mib 4096 --vram-limit-mib 4608 --vram-reserve-mib 2048 --gpu-target-percent 40 --gpu-busy-percent 50 --idle-minutes 1
```

### Pacing active requests

`--gpu-target-percent` enables best-effort pacing. It requires NVML and an
engine reporting `round_pacing_v1` in `version --json`. Use a target below
the optional `--gpu-busy-percent` cutoff. Without a target the scheduler
keeps its original launch behavior. The target is independent of the
memory profile, so a workstation can use large caches with slower launches.

The launcher samples whole-device activity roughly once a second. It uses
the highest reading across visible NVIDIA cards, including other workloads.
It reduces the permitted duty cycle when above target and restores it
gradually when below. Workers read a private feedback file at most four
times a second. At the end of each round, the scheduler computes a pause
from elapsed service time and the current duty cycle. A 10 ms round at 40%
duty requests 15 ms of idle time. The pause is capped at 100 ms and the
worker can still handle cancellation. Lower duty settings also reduce prompt
batch sizes. These controls apply to generation rounds. Loading, calibration
and individual kernels can exceed the target. Throughput may fall, and
energy per token must be measured separately.

Add `--expert-balance` to a GPU target to let the scheduler favor CPU
execution for eligible streamed expert cache misses. This requires
`expert_balance_v1` in the engine's capabilities. The first feedback byte
sets duty. An optional second byte scales the estimated CPU work cost from
85% to 150%. When GPU activity exceeds the target by more than two points,
CPU usage below 65% and at least 512 MiB above the RAM reserve allow a
gradual CPU preference. CPU usage at or above 85% or low RAM headroom
discourages CPU work. GPU-resident experts keep their existing path.
Fully resident models may see no change from balancing.

The scheduler first measures neutral decode throughput for a single request.
Each sample spans at least eight accepted tokens and four rounds. If two
consecutive samples with a CPU preference fall below 85% of the neutral
rate, the scheduler removes that preference for the rest of the continuous
decode sequence. A different request, batched work or prefill clears the
comparison. Short requests may finish before a trial starts. CPU pressure
can still discourage CPU work and the GPU duty limit remains in force.
This comparison uses round service time, excluding deliberate pacing waits.
It cannot guarantee end-to-end speed or establish a speedup over Ollama.

Use `--measure-energy` to record GPU joules and joules per output token
in request metadata and logs when NVML counters and token counts are
available. These readings cover all visible NVIDIA GPUs over the request
window, including other applications and overlapping requests. They exclude
CPU energy. With a positive completion count, `request_seconds` and
`request_output_tokens_per_second` remain available even without energy
counters. Timing includes prompt processing and streaming consumer delays
through the usage frame. Compare isolated requests with similar prompts and
output lengths. Both options default to off.

`--gpu-busy-percent` requires NVML. It checks whole-device activity, including
other applications. High activity blocks startup and delays new requests.
Three consecutive high readings about a second apart stop the private engine
and interrupt active requests. A reserve breach or lost required telemetry
also stops it. Restart Velune after resolving the pressure. Brief peaks can
exceed the threshold. This guard cannot pace an individual kernel or guarantee
lower energy consumption.

Use `--max-concurrent-requests` to override the profile within the provider's
concurrency ceiling. Idle unloading defaults to five minutes with a profile.
Strict mode defaults to true. If a recognized MoE fails selection, both
`/model` and `velune models use` refuse automatic Ollama fallback. Direct
Ollama requests and unidentified model files are outside these controls.
Set `"strict": false` in the file to allow selection fallback. Saved overrides
survive profile changes. Close Velune and remove individual keys to restore
profile defaults, or move the file aside to disable the policy.

## Test

To check an installed engine against an Ollama MoE, run this from the repository
root in a fresh PowerShell session. Set the paths explicitly because pytest
isolates the user profile. This check may run GPU calibration and
updates Velune's local discovery cache. It never requests token generation.

```powershell
$env:VELUNE_ENGINE_DIR = .venv\Scripts\python.exe -c "from velune.providers.engine_manager import engine_home; print(engine_home())"
$env:OLLAMA_MODELS = "D:\Ollama"
$env:VELUNE_TEST_MOE_MODEL = "lfm2.5:8b"
.venv\Scripts\python.exe -m pytest -s tests/test_engine_native.py
Remove-Item Env:VELUNE_TEST_MOE_MODEL, Env:OLLAMA_MODELS, Env:VELUNE_ENGINE_DIR
```

For Rust family tests, change into `engine/` first.

```sh
cargo test -p velune-family-qwen35
```

Family tests read exported model headers:
`cargo run -p velune-service-catalog-tool -- headers --output DIR --model-store STORE`, then set
`VELUNE_CATALOG_HEADERS=DIR/headers`.

## Licence and credit

Based on the Magnitude inference engine by Magnitude AI Inc., which designed the streaming of experts from RAM and SSD.
Apache-2.0, with changes for Velune; see [NOTICE](NOTICE).
