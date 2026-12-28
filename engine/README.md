# Velune engine

Velune can launch a private local inference server. The design target is to run **mixture-of-experts
(MoE) models already stored by Ollama**. Depending on the serving profile, the engine can keep frequently
used weights on a GPU and fetch selected experts from host memory or the original model file.

This folder documents how the engine connects to Velune and holds the source of a **new engine that is being written
from scratch**. Sections 1 to 11 describe the separate server provider. Existing server installations keep priority.
The Rust worker also connects directly to the CLI. See [Source code](#12-source-code) for build instructions.

## Try native chat and tools

The [platform wheels](../docs/getting-started/platform-support.md) bundle the Rust worker.
Check the installation with `velune-engine version --json`. On a fresh platform wheel installation, start `velune` and choose `/connect velune-engine`.

For a source checkout, use a trusted Rust build and the project environment.

```powershell
$env:VELUNE_NATIVE_ENGINE = (Resolve-Path .\engine\target\release\velune-engine.exe).Path
# Optional when your LFM2 MoE model is already in a registered local Ollama store
$env:VELUNE_NATIVE_MODEL = (Resolve-Path "D:\Models\my-model.gguf").Path
.\.venv\Scripts\velune.exe
```

Choose `/connect velune-engine` and select a model. Discovery checks GGUF metadata without
starting inference. The first request starts one `serve-chat` process over pipes with
`--profile=portable` and up to 4,096 tokens of context. It refuses custom installed-engine `resources.json` policies. Remove the two
environment variables and restart Velune to return to the installed backend.

The CLI and Python bridge accept OpenAI function tools with auto, required, none or named
selection. They buffer tool-enabled turns until completion, parse JSON or LFM2 calls and
validate all arguments against JSON Schema Draft 2020-12 before releasing the batch.
Use local schema references. The CLI applies its usual permissions. The bridge only returns calls
to its client. Invalid tool output fails the request. Generation can still produce malformed calls.
The raw Rust protocol remains text-only.

| | |
|---|---|
| Status | Experimental |
| Bundled Rust worker | In the Velune packages for Windows x64, Linux x64 and Apple Silicon since 0.9.14 |
| Separate server | Windows x64 only. No download. Velune uses one that is already installed |
| Provider ID | `velune-engine` |
| Previously reported end-to-end test | `inkling-2-mini` only |
| Speed against Ollama | Installed engine: not measured. New source: slower, with less RAM. See [Measured against Ollama](#measured-against-ollama) |
| Attribution | See [NOTICE](../NOTICE) |

**Contents:** [Scope](#1-scope-local-ollama-moe-models-only) · [Requirements](#2-requirements) ·
[How it works](#3-how-it-works) · [Selecting a model](#4-what-happens-when-a-model-is-selected) ·
[Code map](#5-code-map) · [Process and API](#6-process-and-api-contract) · [Settings](#7-settings) ·
[Security](#8-security-and-privacy) · [Known gaps](#9-known-gaps) · [Tests](#10-tests) ·
[Rules for changes](#11-rules-for-changes) · [Source code](#12-source-code)

## 1. Scope: local Ollama MoE models only

This section defines the target policy. The current gaps are listed below. The engine must run a model only when **every** condition below is true. Everything else stays on its own provider.

| # | Condition | Checked by | If it is false |
|---|---|---|---|
| 1 | `providers.moe_engine` is on (the default) | `_pick_server`, and the `/model` handler | Ollama runs the model |
| 2 | The model's provider is `ollama` | `moe_file` | Its own provider runs it |
| 3 | The Ollama address is this computer (`localhost`, `127.0.0.1` or `::1`) | `ollama_model_file` | Ollama runs the model |
| 4 | The model's file is in a local Ollama store | `ollama_model_file` | Ollama runs the model |
| 5 | The file's GGUF header has `<architecture>.expert_count` above 1 | `is_moe_file` | Ollama runs the model |
| 6 | The engine is installed correctly | `installation_issue` | See [Fallback](#fallback) |
| 7 | The engine can read the file and reports that it fits | `model_for_file` | See [Fallback](#fallback) |

**Out of scope:** ordinary (dense) models, cloud models, a remote Ollama server, LM Studio, standalone GGUF files and
downloads from Hugging Face.

Dense models are excluded because they use all their weights for every token, so there are no idle experts to move out
of GPU memory.

The model's name never decides whether it is an MoE model. Only the file header does. Velune keeps no list of
supported architectures either: the engine accepts or rejects each file and gives a reason.

> The current code is wider than this scope. See [Known gaps](#9-known-gaps).

## 2. Requirements

### Software
- Windows x64.
- An installed engine (layout below).
- Ollama, with at least one MoE model already pulled.
- Optional: the `nvml` extra (`velune-cli[nvml]`), for NVIDIA memory readings, pacing and energy measurements.

### Hardware targets

| Backend | Minimum |
|---|---|
| CUDA | NVIDIA RTX 30 series or newer (compute capability 8.0), driver R525 or newer |
| Vulkan | A Vulkan 1.3 device with the features the engine needs. Older cards may qualify after feature checks |
| CPU | x86-64-v2 processor |

These are candidate compatibility floors for the existing runtime. Actual support depends on the build,
driver, device features and model. Validate each backend separately before publishing support claims.

There is no fixed RAM or VRAM minimum: the engine assesses each model against the computer. A fast internal SSD
matters when a model does not fit in GPU memory and RAM together, because the missing experts are read from disk.

### Installation layout

The engine home is `engine/` inside Velune's user data folder (`%LOCALAPPDATA%\Velune\Velune\engine` on Windows).
Set `VELUNE_ENGINE_DIR` to use another folder.

```text
<engine home>/
├── installation/
│   ├── installation.json                       required
│   ├── bin/velune-engine.exe                   required
│   ├── catalog/model-planner-inputs.bundle     required
│   └── runtime/
│       ├── nvrtc64_120_0.dll                   required on Windows
│       └── nvrtc-builtins64_129.dll            required on Windows
├── models/                 the engine's own model store
├── cache/                  the engine's cache
├── local-models.json       model folders passed to the engine
├── models.json             last known model list
├── resources.json          optional resource settings
└── engine.log              log of the latest start
```

`installation.json` must contain exactly these two keys:

```json
{"schemaVersion": 1, "nativeBuild": "<build id>"}
```

`installation_issue()` checks this layout without starting the engine or touching the GPU. It checks selected
files and the runtime directory for symlinks. File presence and size do not establish authenticity.

## 3. How it works

```text
┌──────────────────────── Velune (Python) ────────────────────────┐
│  /model · velune models use                                     │
│        │                                                        │
│  engine_select      Is it a local Ollama MoE model?             │
│        │ yes                                    │ no            │
│  engine_manager     start and watch             └──> Ollama     │
│        │                                                        │
│  engine_models      Does it fit?                                │
│        │                                                        │
│  velune_engine      chat provider                               │
└────────┼────────────────────────────────────────────────────────┘
         │ HTTP on 127.0.0.1, random port, per-run token
┌────────▼──────── velune-engine.exe (separate process) ──────────┐
│  GPU: weights every token needs, plus experts that fit          │
│  RAM: more experts                                              │
│  Storage: original Ollama model file                            │
└─────────────────────────────────────────────────────────────────┘
```

- **Ollama is the model library.** The engine reads Ollama's files where they are. The target forbids a second persistent weight store. Loading and staging still use memory.
- **The engine serves the selected model directly.** Other providers retain their own chat traffic.
- **Model handoff is best effort.** The interactive path attempts to unload the previous Ollama model or
  stop its own engine. An unload can fail. Other programs can still hold GPU memory.
- **The rest of Velune is unchanged.** Tools, permissions, modes and memory treat the engine like any other local
  provider.

## 4. What happens when a model is selected

1. The user picks an Ollama model with `/model` or `velune models use`.
2. `moe_file()` applies conditions 2 to 5 and returns the model's file, or `None`.
3. Before unloading anything, both selectors check placement if no resource profile is configured.
   A local Ollama model already fully on GPU stays there. For an idle daemon, Velune estimates whether
   one NVIDIA GPU has room for the file plus the larger of 1 GiB or 25% overhead, leaving 15% of total
   VRAM free. This is a speed heuristic. Context size and runtime allocations can change actual placement.
   Partial placement, failed probes and configured profiles keep the normal engine checks. If moving
   to an installed engine, `/model` attempts to release the previous Ollama model.
4. `engine_choice()` checks the installation and calls `ensure_running()`, which starts the engine if needed.
5. `model_for_file()` sends the engine the current Ollama folders, refreshes its list and matches the exact file.
6. The engine assesses the model. The polling loop has a 180-second target. An in-flight HTTP call can overrun it.
7. If a profile fits, Velune switches to the engine's version, with the context length the engine will serve.
8. The choice is saved, so it is restored at the next launch without starting the engine.
9. **The weights load on the first message**, not on selection. The adapter sets a 900-second HTTP read timeout. This is not a total reply deadline.

### Fallback

When condition 6 or 7 fails, the result depends on the resource settings:

| Settings | Result |
|---|---|
| No `resources.json` | Ollama runs the model, and Velune shows the reason |
| `resources.json` with `"strict": true` (its default) | The switch is refused and the previous selection remains, though its weights may have been unloaded |
| `resources.json` with `"strict": false` | Ollama runs the model, and Velune shows the reason |

An invalid `resources.json` counts as strict once an engine candidate is identified. Velune never relaxes limits because a file is damaged.

## 5. Code map

### Engine modules

| File | Responsibility | Main names |
|---|---|---|
| [engine_select.py](../velune/providers/engine_select.py) | Decides between the engine and Ollama | `is_moe_file`, `ollama_model_file`, `moe_file`, `engine_choice` |
| [engine_manager.py](../velune/providers/engine_manager.py) | Paths, installation check, start, stop, monitoring | `engine_home`, `installation_issue`, `ensure_running`, `stop` |
| [engine_models.py](../velune/providers/engine_models.py) | Client for the engine's model API | `EngineModels`, `model_for_file`, `fitting`, `download` |
| [engine_resources.py](../velune/providers/engine_resources.py) | Memory budgets, GPU readings, pressure guard | `ResourcePolicy`, `plan`, `preflight`, `verify`, `PressureGuard` |
| [adapters/velune_engine.py](../velune/providers/adapters/velune_engine.py) | Chat provider, built on the LM Studio adapter | `VeluneEngineProvider`, `descriptor` |
| [discovery/velune_engine.py](../velune/providers/discovery/velune_engine.py) | Lists models without starting the engine | `VeluneEngineDiscovery` |

### Where Velune uses them

| File | Connection |
|---|---|
| [cli/handlers/model.py](../velune/cli/handlers/model.py) | `/model`: server choice, freeing memory, strict refusal |
| [cli/commands/models.py](../velune/cli/commands/models.py) | `velune models use` and `velune models resources` |
| [cli/handlers/engine_connect.py](../velune/cli/handlers/engine_connect.py) | `/connect velune-engine` |
| [cli/handlers/local_connect.py](../velune/cli/handlers/local_connect.py) | Sends `/connect velune-engine` to the handler above |
| [cli/handlers/providers.py](../velune/cli/handlers/providers.py) | Stops the engine when it is disconnected |
| [cli/repl.py](../velune/cli/repl.py) | Stops the engine when Velune exits |
| [providers/registry.py](../velune/providers/registry.py) | Creates the provider and applies its request limit |
| [providers/catalog.py](../velune/providers/catalog.py) | Name and description in the provider list |
| [providers/validation.py](../velune/providers/validation.py) | Reports whether the engine is installed |
| [providers/discovery/scanner.py](../velune/providers/discovery/scanner.py) | Includes the engine in model discovery |
| [providers/ollama_locations.py](../velune/providers/ollama_locations.py) | Finds Ollama's model folders |
| [providers/local_import.py](../velune/providers/local_import.py) | Reads GGUF headers, including `expert_count` |
| [models/identity.py](../velune/models/identity.py) | Shows the Ollama name instead of the engine's ID |
| [kernel/config.py](../velune/kernel/config.py) | The `providers.moe_engine` setting |

## 6. Process and API contract

This is the installed runtime interface. Catalog operations are legacy dependencies pending the client migration.
The offline discovery path reads cached descriptors. A direct provider `list_models()` call can start the server.

### Start

```text
velune-engine serve
  --bind=127.0.0.1:0
  --exit-on-stdin-eof
  --installation=<home>/installation/installation.json
  --model-store=<home>/models
  --cache-root=<home>/cache
  --local-models-config=<home>/local-models.json
  --memory-limits-config=<temporary file>       only with resources.json
  --model-idle-timeout-minutes=<minutes>        only with resources.json
```

| Item | Contract |
|---|---|
| Token | Passed in the `VELUNE_ENGINE_TOKEN` environment variable. Every request sends `Authorization: Bearer <token>` |
| Ready signal | One stdout line: `VELUNE_ENGINE_READY {"origin": "http://127.0.0.1:<port>"}` |
| Start limit | 90 seconds. Any host other than `127.0.0.1` is refused |
| Normal stop | Velune writes `{"type":"shutdown"}` to stdin and waits 12 seconds, then ends the process tree |
| Velune crash | The stdin pipe closes and the engine must exit |
| Feedback | With GPU targeting, `VELUNE_ROUND_DUTY_FILE` points to one duty byte and optionally a CPU cost byte |
| Logs | stderr goes to `engine.log` |

### HTTP endpoints

| Endpoint | Use |
|---|---|
| `GET /v1/models` | Models and their context lengths |
| `POST /v1/chat/completions` | Chat, streaming and tool calls |
| `GET /api/v1/hardware` | Confirms the memory limits were applied |
| `GET`, `PUT /api/v1/local-models/configuration` | Reads and updates the Ollama folders |
| `POST /api/v1/local-models/refresh` | Rescans the folders |
| `GET /api/v1/local-models` | Local model files |
| `GET /api/v1/model-assessments` | Whether each model fits, and why not |
| `GET /api/v1/explore` | The engine's model catalog |
| `/api/v1/downloads` | Catalog downloads, outside the intended scope |

The engine does not provide embeddings.

### Capabilities

`velune-engine version --json` lists what a build supports. Velune checks two before using them:

| Capability | Needed for |
|---|---|
| `round_pacing_v1` | `gpu_target_percent` |
| `expert_balance_v1` | `expert_balance` |

## 7. Settings

### Turn engine routing off

```toml
[providers]
moe_engine = false
```

### Limit RAM and VRAM

Without `resources.json`, the engine uses its own defaults. Preview a budget, then save it:

```sh
velune models resources --profile balanced
velune models resources --profile balanced --save
```

| Profile | Memory left free | Requests at once |
|---|---:|---:|
| `eco` | 25% of the total | 1 |
| `balanced` | 15% of the total | 2 |
| `performance` | 10% of the total | Velune's provider limit |

For RAM and for each monitored NVIDIA GPU, **budget = memory free now − memory left free**, capped by any limit the
user sets. It is recalculated at every engine start, so the same settings suit both small and large computers. A
budget under 512 MiB stops the start.

| Setting | Effect |
|---|---|
| `ram_limit_mib`, `vram_limit_mib` | Maximum memory the engine may use |
| `ram_reserve_mib`, `vram_reserve_mib` | Memory left free, instead of the profile's percentage |
| `idle_minutes` | Unload an idle model after this long (default 5) |
| `max_concurrent_requests` | Requests at once, never above the provider limit |
| `gpu_target_percent` | Slow the engine down toward this GPU activity |
| `gpu_busy_percent` | Stop the engine after one high reading at startup or three in a row during monitoring |
| `expert_balance` | Prefer the CPU for some experts when the GPU is busy. Needs `gpu_target_percent` |
| `measure_energy` | Record GPU energy per output token |
| `strict` | Refuse the switch instead of falling back to Ollama (default true) |

The request counts are defaults. An explicit concurrency override is capped by the provider limit. The 512 MiB
check applies to calculated host and monitored device budgets. An unmonitored GPU uses a separately configured cap.

Without NVML, set `vram_limit_mib` for a separate GPU. Otherwise Velune cannot confirm its limit and refuses to start
the engine with a policy.

While a policy is active, Velune checks memory about once a second. If free memory drops below the reserve, it
**stops the engine**, which interrupts the current reply. Restart Velune to try again.

## 8. Security and privacy

- **This computer only.** The engine listens on `127.0.0.1` on a random port and needs a token made for that run.
- **Environment filtering.** Velune removes known provider key variables and names containing `OTEL`. Other environment values can still be inherited.
- **No system proxy.** Engine traffic and its token never go through one.
- **No permission bypass.** Tool calls from an engine model go through the same permission gate as any other model's.
- **Local stays local.** A turn on a local model never falls back to a cloud provider.
- **Only its own process.** Velune stops only the engine it started.

## 9. Known gaps

| Gap | Effect | Needed |
|---|---|---|
| `/connect velune-engine` offers catalog models and downloads them from Hugging Face | Breaks the Ollama-only scope | Remove the catalog and download path, and list only local Ollama MoE models |
| `moe_ids` includes catalog models, and `with_ollama_roots` keeps non-Ollama folders | Models from outside Ollama can be listed | Keep only files in Ollama stores |
| A GGUF header that takes over 3 seconds to read counts as "not MoE", and that answer is kept until cache eviction, a file change or restart | A model on a slow or sleeping drive goes to Ollama without a reason, even in strict mode | Do not remember failed reads, and report them |
| Installation help points to missing build sources | New users cannot install the engine | Correct the help and provide verified release artifacts or reproducible source builds |
| No speed or memory comparison of the installed engine with Ollama | Its benefit is unproven. Only the new source has been [measured](#measured-against-ollama) | Measure first-token time, tokens per second, RAM and VRAM on the same models |
| Only one model tested end to end | Other models may be listed but fail or run slowly | Test each supported architecture with chat and tool calls |

Being listed, or reported as fitting, does not show that a model runs at a useful speed.

## 10. Tests

These use a fake engine and need no GPU:

```sh
python -m pytest tests/test_velune_engine.py tests/test_engine_models.py tests/test_engine_resources.py tests/test_moe_engine_choice.py
```

| File | Covers |
|---|---|
| [test_velune_engine.py](../tests/test_velune_engine.py) | Start, stop, token, installation check, resource guard |
| [test_engine_models.py](../tests/test_engine_models.py) | MoE detection, matching Ollama files, rejection reasons |
| [test_engine_resources.py](../tests/test_engine_resources.py) | Budgets, profiles, pacing, GPU readings |
| [test_moe_engine_choice.py](../tests/test_moe_engine_choice.py) | Engine or Ollama, fallback, strict mode |

[test_engine_native.py](../tests/test_engine_native.py) checks a real installed engine and a real Ollama model. It
generates no text, but it may calibrate the GPU. Tests isolate the user profile, so set all three variables
(PowerShell):

```powershell
$env:VELUNE_ENGINE_DIR = "<engine home>"
$env:OLLAMA_MODELS = "<Ollama model folder>"
$env:VELUNE_TEST_MOE_MODEL = "lfm2.5:8b"
python -m pytest -s tests/test_engine_native.py
```

## 11. Rules for changes

1. Keep the scope: local Ollama MoE models only.
2. Decide from the file header, never from the model's name.
3. Read Ollama's files in place. Never change, move or copy them.
4. Keep passive model discovery offline. Separate it from explicit live assessment.
5. Never skip a missing expert to save time. Fail with a clear error instead, because the answer would be wrong.
6. Keep the engine on loopback, with a token, and without API keys.
7. Always tell the user which server was chosen, and why.
8. Do not claim a speed or memory gain without a measurement.
9. Preserve applicable license and attribution notices. See [NOTICE](../NOTICE).

## 12. Source code

A Rust workspace. Each crate has one job and may only use the crates above it in this table.

| Crate | Job |
|---|---|
| [contracts](crates/contracts/src) | The error type every other crate returns |
| [artifacts](crates/artifacts/src) | Reads model files: header, tensor positions, encodings |
| [families](crates/families/src) | Describes a model: layers, sizes and tensors. One file for each model family |
| [planner](crates/planner/src) | Decides how much memory each part may use, before anything is loaded |
| [kernels](crates/kernels/src) | Arithmetic: unpacks weights, multiplies matrices, activations |
| [executor](crates/executor/src) | Runs the model: as a graph on the graphics card, or on the processor |
| [service](crates/service/src) | The `velune-engine` program |
| [fixtures](crates/fixtures/src) | Writes small model files for tests only |

### Build and test

Install [rustup](https://rustup.rs) and the Microsoft C++ build tools, then run these inside `engine/`. The Rust version
is pinned in `rust-toolchain.toml`.

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
cargo run --locked --bin velune-engine -- version --json
cargo run --locked --bin velune-engine -- inspect <model file>
cargo run --release --locked --bin velune-engine -- predict crates/fixtures/data/tiny.gguf --tokens=1,2,3 --count=2
```

If this checkout is inside a synced folder such as OneDrive, set `CARGO_TARGET_DIR` to a folder outside it first.

### Model profiles in this workspace

The original LFM2 MoE path supports token prediction and has an experimental LFM2 chat template.
The additional `llama` MoE path accepts bias-free, full-attention models with grouped query attention,
adjacent rotary pairs, normalized selected softmax weights and separate gate, up and down expert
tensors. Use `predict` or `serve-tokens` with that profile. Dense variants, sliding windows,
rotary scaling and extra tensors are rejected. The new profile still needs numerical comparison
with a reference model before use. The existing CLI provider selection remains unchanged.

The experimental `qwen3moe` profile supports token prediction with full attention,
per-head query/key RMS normalization, split-half rotation and separate expert projections.
It requires explicit key length, rotary base and expert inner width. Shared experts and
hybrid or recurrent architectures (including Qwen3.5) are outside this profile.
Use `tools/check_tiny_with_llama.py --qwen3-moe --engine <exe> --server <llama-server>`
to compare nonzero synthetic weights. Chat templates remain limited to LFM2.

### CPU prediction and memory limits

The fixture command should return generated token IDs `[6, 30]`. The first prediction comes from the last prompt
logits. Two output tokens therefore require one additional decode step. Use `decode_steps / decode_seconds` for
compute throughput when both values are positive. `generate_seconds` also includes candidate selection and reporting
work in the loop. `decode_steps / token_seconds` is the speed from one token to the next, including the choice of
the token. Older runs performed an extra forward pass, so remeasure before comparing speeds.

The planner starts at the shorter of the prompt length and 256 tokens, then tries smaller steps if necessary.
The GPU graph takes up to 512 tokens per step, or up to 2,048 if some experts are missing on the card.
The executor checks the model's plan on load and enforces its context, step and thread limits. Each loaded model
owns one active sequence. Drop that sequence before creating another. Separate loaded instances cannot exchange
sequence state, even when they use the same file.

`--memory-mib` sets a process budget and `--reserve-percent` requests free host memory (default 15%, minimum 3 GiB even with an explicit percentage).
The CPU engine samples memory at layer and expert boundaries, at most once per 250 ms during normal execution.
It can reduce the expert cache and return `DOES_NOT_FIT` if there is insufficient headroom after eviction.
These are sampled controls. A large allocation, slow read or other process can still cause temporary overruns.
The reported expert bytes count packed weights. They exclude allocator overhead and the operating system's file cache.

For reference comparisons, `tools/compare_with_llama.py --max-difference 0.01` adds a strict check to the usual
model, engine and server arguments. It requires matching generated IDs and top candidate sets as well as the
specified probability tolerance. Choose the tolerance for the model and numerical precision under test.

When memory falls below the reserve, the cache releases older experts and measures again for up to
eight passes. The final pass drops all remaining host experts if necessary. Four healthy samples with
32 MiB of spare headroom allow a gradual increase up to the original plan.

Use `--threads=4` with `predict`, `serve-tokens` or `serve-chat` to select four CPU compute
workers. The default is one fewer than the available logical processors, with a minimum of one.
This count determines the planner's per-worker memory allowance. It excludes file readers and
GPU driver threads. The local benchmark accepts `--threads 4` for engine runs and records the
effective count in `memory.threads`. Ollama runs keep their own settings.

### Portable placement

Run `velune-engine system --json` to inspect host memory, CPU capacity and Vulkan
candidates without loading weights. A candidate still needs valid telemetry and room for
the model. Pass `--profile=portable` to use the native CLI policy. It tries monitored
GPU placement, reduces the prompt step when necessary, and supports guarded CPU
streaming when the GPU is unsupported or the fixed weights cannot fit. A live guard
failure stops work. Use `--profile=cpu` to skip the GPU. These profiles work in the
HTTP bridge with the space-separated option syntax too.

CPU inference caps batches at 32 tokens and uses one to three readers for confirmed
expert misses. CPU utilization and RAM are checked during loading and between layers.
CPU package temperature is unavailable. During hybrid generation the CPU can run
selected experts while the remaining weights arrive. Results are summed in the
original order.

The CPU and portable profiles start with a 2,688 MiB process ceiling. They allow
3,584 MiB when free RAM exceeds the required reserve by at least 4,352 MiB
(7,424 MiB free with the 3 GiB reserve). The native CLI checks before launch and
the worker checks again after opening the model. Larger hosts can use a higher
ceiling of 2,688 MiB plus the lesser of a third of installed RAM above 16 GiB
and half of free RAM above 8 GiB. The maximum is 16 GiB. Available memory and
explicit smaller limits still apply. Weights outside the expert layers must fit.

### Laptop profile

Pass `--profile=laptop` to `predict`, `serve-tokens` or `serve-chat`, or `--profile laptop`
to the HTTP bridge. This opt-in policy requires a GPU build, a compatible GPU graph and
working temperature, utilization and memory readings. It refuses disabled safeguards or CPU
fallback. Standard launches are unchanged.

- Use a third of available logical processors rounded down, with one to six Rayon workers
  and up to four concurrent weight readers. A smaller explicit thread count wins.
- At work boundaries, pause at 67 C GPU temperature. Resume after 500 ms at or below
  63 C. Stop at 73 C, on lost GPU readings, or after five seconds on hold.
- Sample system CPU and device GPU utilization about every 200 ms during work. Pause
  when either reaches 85% and wait for both to fall to 70% or less. CPU temperature
  is not measured. Already submitted work can finish during a pause.
- Budget at most 2,688 MiB for the process. At startup, reduce that ceiling if needed to
  leave another 512 MiB free above the normal RAM reserve. A smaller explicit RAM cap wins.
  The reserve remains at least 3 GiB. The extra startup margin can be consumed by other apps.
- Keep the GPU planner's 15% reserve and tighter GPU weight limits. Stop below
  3,200 MiB available RAM or 1,250 MiB free VRAM. These checks run during weight
  loading, inference and idle checks. They cannot enforce instantaneous limits.
- The native CLI requires a rebuilt worker reporting `resources.load_guard=true`.
  The token protocol reports cumulative load holds and seconds in `device_memory`.
  Load holds can overlap thermal holds.

The worker's ready record and token results include `resources` with the selected profile,
thread count, process budget, planned host bytes, host expert budget and placement
(`gpu` for all experts on the card, `hybrid` for partial placement, or `cpu`).
The reported budgets are estimates. The independent watchdog used during laptop benchmarks
is external to the worker.

The decoder accumulates Q4_K and Q6_K dot products from packed bytes. By default one
background reader fetches the next selected expert. Use `--prefetch=off` to disable this
or `--prefetch=2`, `3` or `4` to try more readers. Only known misses in the same layer
are queued, in execution order. The cache reserves their full weight bytes before submission
and falls back to demand reads when space runs out. A failed background read releases
its reservation and gets a synchronous retry on demand. `prefetch_failures` counts failed
reads and `prefetch_peak_since_load` records the most simultaneous reservations. The eviction order gives reused weights a
bounded priority bonus. The memory pressure controls can still release every host expert.

`read_seconds` includes background reads that overlap with computation. Avoid adding it to decode
time. `prefetch_wait_seconds` measures the time spent waiting for those reads.
`prefetch_discards` counts completed reads released before first use, and `evictions` counts host
cache removals under pressure or to make room. The OS may serve these reads from its file cache.

### The whole model as a GPU graph

`--gpu-graph` runs every step of a mixture-of-experts model (LFM2, Qwen3 or Llama) on the graphics card. Build with
`cargo build --release --locked --features gpu`. It needs fixed 32-lane Vulkan subgroups on a discrete GPU. NVIDIA uses NVML. The experimental Linux AMD path checks a unique PCI device, VRAM, GPU load and the hottest exposed amdgpu temperature sensor. Only simulated AMD counters have been tested. With `auto`,
the default, the engine uses the graph if the card and the model are suitable, and the processor otherwise. `on` makes
that an error, and `off` always uses the processor. The `ready` line of a worker says which it is (`mode`) and why
(`mode_reason`). Only LFM2 has been compared with a real model. Qwen3 and Llama were checked with small random models.

```powershell
& $exe predict $blob --tokens=1,2,3 --count=8
```

For experimental temperature control, pass `--gpu-graph=on --gpu-guard=on` to the
engine. This requires GPU temperature readings and defaults to off. The guard
adds short pauses based on host time spent uploading weights and waiting for GPU
results. It samples at work boundaries, pauses at 70 °C until readings stay at
or below 65 °C for half a second, and fails on a missing reading, a reading of
75 °C or a five-second cooling timeout. A guarded execution failure ends the worker.
The guard can materially reduce throughput. It cannot cap instantaneous CPU or
GPU use, interrupt queued work or prevent temperature spikes between readings.
Use independent monitoring for trials. The JSON reports `device_memory.peak_gpu_c`
over the graph lifetime and `pacing_seconds`, `cooling_holds` and `cooling_seconds`
per phase.

During single-token generation the GPU graph can reuse a displaced CPU expert's
packed matrix allocation for an equally sized incoming matrix. This uses the new
expert's memory budget. Each matrix is read in full. The per-phase JSON field
`reused_buffer_bytes` counts bytes read into reused storage. These bytes still
count toward `bytes_read`.

The weights get the card's free memory, except the 15% of the card that stays free and an allowance for history, scratch
space, the driver and an extra 128 MiB of headroom. `--gpu-mib` can lower this limit. It is refused with
`--gpu-graph=off`. The GPU graph requires device memory readings even with a weight cap. Without them, auto mode
uses the CPU and forced GPU mode reports an error. The graph samples free GPU memory after loading, at sequence
start and at layer or step boundaries when 100 ms has elapsed. The RAM store checks once a second at those
boundaries. Idle workers check every second. A detected reserve breach or loss of GPU telemetry ends the worker
so its allocations can be released. Sampling cannot prevent another program consuming memory between checks. What is left after all other weights becomes slots for experts:

- **Every expert has a slot** (`lfm2.5:8b` from about 4,920 MiB): all weights load at the start, and a token is one
  submission.
- **Some have** (`lfm2.5:24b`): the host reads the router's scores in each layer. For a single token, the card runs the
  experts that have a slot, and the processor runs the others at the same time. In a prompt, every expert runs on the
  card, and missing ones replace those used least.
- **Less than one slot in each layer, or another kind of model**: with `auto`, a message on standard error says why, and
  the whole model runs on the processor.

Experts without a slot are kept in RAM, as many as `--memory-mib` and `--reserve-percent` allow. Without `--memory-mib`, that
is all free RAM except the reserve, if there are enough experts to fill it. The rest are read from the file each time. Free
RAM also helps the engine without being given to it, because Windows keeps parts of the file there. An expert that is used often moves to the card. The engine
checks once per second, while it works and while it waits, and gives RAM back if other programs need it.

```powershell
& $exe predict $blob --tokens=1,2,3 --count=8 --gpu-mib=3000 --memory-mib=1900
```

`--prefetch` does not change the graph. In its statistics, `device_hits` are experts found on the card, the other `hits`
were in RAM, and `misses` came from the file. A model with every expert on the card counts one hit for each expert and
token.

The history of the attention layers is stored in 16 bits, which halves its memory. On 2,227 places in real text, 99.2% of
the next tokens stayed the same as with 32 bits. After such a change, `crates/executor/tests/same_next_token.rs` compares
a build with an earlier one.

Results also differ from the processor's in the last bits, because sums run in another order. With a 32-bit history, the ten
best log-probabilities stayed within 0.0001 on prompts of up to 512 tokens. In longer texts two experts can score so nearly
the same that the last bit decides between them, and the results then move apart, by up to 0.8 in local comparisons. With
the same experts chosen, they stayed within 0.0001 at 2,048 tokens too.

The first run of a newly built program loads about 9 seconds slower, once, when it opens the card. Leave that run out of
measurements.

Start with `crates/executor/src/graph.rs`. Each shader in `crates/kernels/src/gpu/shaders` is tested against the
processor's function, and `crates/executor/tests/graph.rs` compares a whole small model. These tests need a discrete GPU:
`cargo test --release --workspace --all-features --locked -- --include-ignored`.

### Reading the phase profile

`predict` and `serve-tokens` return request-local `phases.prompt` and `phases.decode`.
One request is a distinct expert in one layer of a step. Row counters include all tokens using
that expert. Host hits, device hits and misses sum to requests. Read bytes are logical file reads.
`device_submissions` counts graph compute submissions, including those reading results and those running expert
batches. It excludes upload-only flushes, state copies and clock maintenance. `gpu_readbacks` counts result reads.
`buffer_bytes` counts requested GPU buffers including weights. Driver allocations, padding by the allocator and upload
staging are outside this count. Free memory readings cover the entire card.

Set `VELUNE_GPU_PROFILE=1` before launching a GPU build with `predict` or `serve-tokens` to populate
`phases.prompt.gpu_stages` and `phases.decode.gpu_stages`. Requires GPU timestamps inside command encoders.
Profiling separates compute passes and adds overhead. Compare throughput with profiling off.
Matrix time includes projections, expert products and vocabulary. Attention includes head preparation, storage and
history scans. Routing covers the router matrix and GPU expert selection. CPU selection is in `choice_seconds`.
Download time measures the GPU copies to the readback buffer. The write, weight upload and copy-out timers measure
host work. Write bytes exclude weight uploads. Without profiling, shader time covers only passes that read results.
GPU wait can include earlier queued work. Overlapping timers must not be added to estimate wall time.

### Persistent token worker

```powershell
'{"tokens":[1,2,3],"count":2}', '{"tokens":[1,2,3],"count":2}' |
    .\target\release\velune-engine.exe serve-tokens crates/fixtures/data/tiny.gguf --context=12
```

Read the first JSON line for readiness, load time and device. Send one object per line through stdin.
The nonempty prompt and requested output together must fit the configured context. Responses include
greedy token IDs, timings and per-request expert counters. The cache peak covers the worker lifetime.
Each request starts with empty sequence state. Malformed requests return an error code and message.
The worker exits on EOF, a line over 1 MiB or five minutes of inactivity between requests.
There is no network listener. The installed chat provider still requires its separate serving API.

### Experimental text chat

`serve-chat <file> --context=2048 --memory-mib=3000` uses the same private pipes and lifetime as
`serve-tokens`. The worker reads the embedded LFM2 byte BPE vocabulary and merges. A fixed ChatML
template inserts the beginning token, role delimiters and assistant prefix. Model-supplied template
code is never executed. Tokenizer and template parity still require validation.

```json
{"messages":[{"role":"user","content":"Explain the plan."}],"max_tokens":64,"temperature":0}
```

Send one line after readiness. Each response line contains a text delta, an error or a final
`done` record with token counts. Supply the complete history on each request. An optional system
message may precede alternating user and assistant messages ending with the user. Chat defaults to greedy text.
Tool calls, images and unknown options are rejected. Template delimiters
inside messages are read as plain text. The request limit is 1 MiB. Use explicit context and
completion limits.

The worker keeps an exact system-message checkpoint in addition to the last turn.
Changing the system text invalidates that prefix. Only one conversation is active.

The optional `choices` field accepts 1 to 128 nonempty strings totaling at most
64 KiB. Each choice must fit the completion budget and round-trip through the
tokenizer. Do not combine it with stop strings. The worker scores branch points,
batches forced spans and emits the complete choice. The native client and bridge
use this for a single required call with small closed schemas (enum, const or
boolean fields). Automatic calls and other schemas retain whole-response validation.
Permission checks still apply.

For a repeatable sampled request on the same build and backend, send a seed.

```json
{"messages":[{"role":"user","content":"Suggest a test."}],"max_tokens":64,"temperature":0.3,"top_p":0.9,"seed":42,"repetition_penalty":1.05,"stop":["<END>"]}
```

| Chat field | Default | Effect |
|---|---|---|
| `temperature` | 0 | 0 to 2. Zero chooses the highest score after penalties. |
| `top_p` | 1 | 0 to 1. Sample from the smallest set reaching this probability mass. Zero is greedy. |
| `seed` | Random | Unsigned 64-bit integer. The random sequence restarts on each request. |
| `repetition_penalty` | 1 | 1 to 2. Penalize each distinct token in the last 64 prompt and output tokens once per step. |
| `stop` | None | One string or a list of one to four. Each is 1–256 UTF-8 bytes. Stop text is withheld even across tokens. |

The completion count includes sampled tokens that triggered a stop. These options apply to
`serve-chat` and its HTTP bridge. Token benchmarks remain greedy.

The worker keeps the newest conversation. If a request continues it, only the new part is read, and
`reused_tokens` in the `done` record says how much was kept. The line `{"cancel":true}` stops the
request before it, which then ends with `"finish_reason":"cancelled"`.

The separate Python bridge binds to 127.0.0.1 and prints the selected port at startup. Supply a
fresh bearer credential via `VELUNE_CHAT_TOKEN`. Keep it private. Run from the engine directory.

```powershell
$env:VELUNE_CHAT_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
python tools/chat_server.py --engine $exe --model $blob --alias local-lfm2 --context 2048 --memory-mib 3000
```

Use an Authorization bearer header with the same credential on `GET /v1/models` and
`POST /v1/chat/completions`. Include `"model":"local-lfm2"` in the HTTP request and set
`"stream":true` for server-sent events. Add `"stream_options":{"include_usage":true}` to a streaming
request for a final usage-only chunk before `[DONE]`. For guarded GPU chat, launch the bridge
with `--gpu-graph on --gpu-guard on`. The bridge accepts one request at a time and starts a fresh
worker after idle expiry. It does not implement the installed provider's management endpoints.
Keep the installed provider in place while evaluating this separate bridge.

If a client disconnects during a streamed answer, the bridge cancels the request. The worker keeps the model and the
conversation. The bridge notices this only when it sends the next piece of text, so not while a long prompt is read. A
request without `"stream":true` runs to its end.

The bridge forwards optional `--threads 4` and `--prefetch 2` to the worker. With a GPU build, the model runs on the card if
possible. `--gpu-graph off` prevents that, and `--gpu-mib 5000` lowers the limit for its weights. These settings apply at
worker startup and cannot be changed by individual chat requests.

### Comparing local runtimes

Use a release build and a local Ollama tag that points to the same model file. Close other inference sessions
first. The benchmark uses Python with psutil and runs the bundled tokenizer on loopback. Run from `engine/`.

```powershell
python tools/benchmark_local.py --server $server --model $blob --tag lfm2.5:24b --engine $exe --prompt $prompt --out $privateDirectory --rounds 3
```

Use `--prefetch off` to disable read-ahead. This benchmark runs the engine on the processor only. For the GPU graph, use
`compare_backends.py` or `compare_total.py` below.
Use a fresh output directory for each comparison.

### Optional local calibration

With one fixed engine arm, add `--arms 2000 --tune prefetch --rounds 3` to compare demand
reads and one to four readers. Alternatively use `--arms 2000 --tune threads --worker-counts 6 10 --rounds 3`.
Each round reverses the order of settings. The tool estimates energy using Windows package 0 power samples and a single NVIDIA GPU energy counter.
Background activity contributes to both. The fastest valid median total time sets a 10% tolerance.
Within it the lowest median energy wins. Missing counters, fewer than three rounds, mismatched
output IDs, fallback or incomplete runs disqualify a setting. The default must qualify too.

To apply a result at startup, pass `--tuning path/to/selection.json` to `tools/chat_server.py`
with the same explicit memory budget and settings, and `--gpu-graph off`. The bridge checks the binary hash, model
filename, size and modification time, CPU count and budgets before applying a thread or reader
count. A null selection leaves the defaults intact. Recalibrate after changing hardware or power
mode. These measurements cover fresh predictions and may differ from sustained chat workloads.

The prompt file should contain the raw template and user text. Each trial requests 64 tokens with greedy decoding.
The default arms use automatic Ollama placement, CPU-only Ollama and CPU prediction at 3000 and 1000 MiB.
The benchmark skips Ollama arms when estimated free memory would leave less than the host reserve, device reserve or
1 GiB of scratch.
Only automatic placement gets credit for free VRAM, using optional NVML readings from a single GPU.
This preflight cannot guarantee actual placement or prevent pressure during a run.
Automatic placement can mix CPU and GPU. Inspect the actual placement before making GPU speed claims.
The tokenizer reads the model before the first trial, and filesystem cache state is uncontrolled. Each engine
trial launches a fresh process. Ollama is asked to unload at the end of each request. Treat short generations,
budget refusals and mismatched token counts as separate outcomes. Keep the output directory private.

### Comparing decode speed on one graphics card

`tools/compare_backends.py` measures this engine and llama-server's own graphics backends in turn, with one
token list and greedy decoding. It fails if any run generates different tokens. Each `--backend` names a folder
beside llama-server and a device from `llama-server --list-devices`.

```powershell
python tools/compare_backends.py $blob --tokens tokens.json --engine $exe --server $server --backend cuda_v13=CUDA0 --backend vulkan=Vulkan1 --engine-option=--gpu-graph=on --out $privateDirectory
```

Compare warm results only, from one session: the first request to a server and other programs change them a lot.

### Comparing whole answers with Ollama

`tools/compare_total.py` times a whole answer from a cold start, in turn with Ollama: loading, reading the prompt and
generating. It empties the file cache before each run by reading another large file. `python tools/compare_total.py --help`
lists the options. A model larger than the free memory can bring the computer to a halt under Ollama, so save your work.

### Measured against Ollama

One laptop (RTX 4060 Laptop with 8 GB, 16 GB of RAM), December 2026, `lfm2.5:8b` with every expert on the card. Most figures
come from one or two runs, and the two programs were measured in different sessions, so treat them as approximate.

| | Ollama | This engine |
|---|---:|---:|
| Generation, short history | 185 tokens/s | 129 tokens/s |
| Generation after 29,904 tokens | 123 tokens/s | 109 tokens/s |
| Reading a prompt of 1,793 tokens | 6,000 tokens/s | 1,015 tokens/s |
| Loading, cold | 6.7 s | 4.1 s |
| Highest RAM of the process | 1,006 MiB | 247 MiB |

The RAM figures leave out the operating system's file cache. `lfm2.5:24b`, which does not fit on this card, has not been compared
with Ollama under equal conditions.

### Finding the cause of an error

An error names its category, then the place from the outside in: file, tensor, detail. For example
`UNSUPPORTED: model.gguf: tensor blk.3.ffn_up_exps.weight: encoding 41 is not known`. Search the source for the last
part to find the check that failed.

A wrong calculation is found the same way. `crates/executor/tests/tiny_model.rs` compares every stage of every layer with
the results of a second implementation, [tools/tiny_model.py](tools/tiny_model.py), and stops at the first difference.
[tools/check_tiny_with_llama.py](tools/check_tiny_with_llama.py) compares that second implementation with llama-server, so
the same misunderstanding cannot hide in both. It also checks the engine with weights packed by ggml.
For example, `2.expert_weights[0]` is the first expert weight in layer 2, so the cause is in `routed.rs`.
