# Velune engine

Velune can launch a private local inference server. The design target is to run **mixture-of-experts
(MoE) models already stored by Ollama**. Depending on the serving profile, the engine can keep frequently
used weights on a GPU and fetch selected experts from host memory or the original model file.

This folder documents how the engine connects to Velune and holds the source of a **new engine that is being written
from scratch**. The new engine has an experimental text-only chat worker. Velune still uses its installed provider. Sections 1 to 11 describe the existing
integration, which works only with an engine that is already installed. See [Source code](#12-source-code).

| | |
|---|---|
| Status | Experimental |
| Platform | Windows x64 |
| Download | None yet. Velune only uses an engine that is already installed |
| Provider ID | `velune-engine` |
| Previously reported end-to-end test | `inkling-2-mini` only |
| Speed against Ollama | Not measured |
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
| No speed or memory comparison with Ollama | The benefit is unproven | Measure first-token time, tokens per second, RAM and VRAM on the same models |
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
| [executor](crates/executor/src) | Runs the CPU model with optional GPU expert projections |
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
The executor checks the model's plan on load and enforces its context, step and thread limits. Each loaded model
owns one active sequence. Drop that sequence before creating another. Separate loaded instances cannot exchange
sequence state, even when they use the same file.

`--memory-mib` sets a process budget and `--reserve-percent` requests free host memory (default 15%).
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

### Optional GPU expert execution

Run `cargo build --release --locked --features gpu`. Add `--gpu-mib=256` to `predict` or `serve-tokens`.
A discrete adapter and room for a whole expert are required. The budget covers aligned packed expert
weights. Leave extra VRAM for the driver, temporary buffers and transfers. Host limits still apply.

Slots are distributed across routed layers in rounds. By default the first experts selected
keep their slots until model shutdown or a GPU memory fallback. A successful upload releases the host copy. A failed upload
stops new promotions and keeps the host copy. Other experts use the frequency-aware host cache backed by the
original file. The working set warning compares one token's upper bound with both budgets.
Actual reuse depends on routing. Check `device_hits`, `device_forwards` and `device_fallbacks`.
Each GPU expert uses two dispatches. The first pairs the gate and up projections and applies SiLU.
The second computes the down projection. For batches of at least four inputs, a workgroup
reuses each unpacked weight for four rows. A partial final group accesses only live rows. CPU single-row Q4_K and Q6_K pairs with matching
formats also share the input traversal. Other CPU pairs use the separate matrix paths.
GPU scratch buffers return to a per-device pool after readback and unmapping. At most two
idle workspaces totaling 128 MiB are retained. The final resident group can run while the
host computes or loads other experts in that layer. Results are combined in router rank order.
Resident experts from a layer share a GPU submission and readback in groups of up to eight experts
and 256 routed rows. Compare `device_submissions` with `device_forwards`. The default policy batches new admissions separately after their host lookups.
Their first use counts as a host lookup and a GPU forward, without counting a GPU hit. Routing and attention run on CPU.

GPU runs reserve 64 MiB of host capacity for transfers before sizing the expert cache.
Queued weight data is limited to 32 MiB per batch. CPU-only promotions are submitted
and drained at layer boundaries, including after errors. Larger matrices are copied in
chunks. The phase counters include upload-only submissions in `gpu_submissions` and
report them separately in `upload_flushes`. The device report includes current and peak
queued weight bytes. Temporary driver allocations and process memory sampling can still
produce short excursions above the host target.

The weight limit counts packed matrices. Temporary workspaces, allocator blocks and driver memory
consume additional space. On an unambiguous NVIDIA adapter the engine uses NVML to check admission
and sample free VRAM between layers. Crossing the 15% reserve or losing an established reading releases
the GPU bank and continues on the host for the worker lifetime. Admission also sets aside
the larger of 512 MiB and one third of the packed budget for estimated overhead. Without an initial reading, only the
weight cap applies. `device_memory` reports this distinction, device-wide samples and optional backend
allocator totals in bytes. These overlapping readings cannot be added. Neither estimates nor sampling
guarantee a hard VRAM ceiling. The benchmark skips ambiguous multi-card preflights.

`--gpu-shared=on` enables GPU execution for whole dense feed-forward blocks shared by all tokens.
At most one quarter of `--gpu-mib` goes to these weights, while preserving room for an expert.
The original host weights remain allocated. `shared_bytes` and `shared_forwards` track placement
and execution. This option has no effect on a model without dense feed-forward layers.
Transfers can cost more than the saved computation.

On a discrete GPU run `cargo test --release --workspace --all-features --locked -- --include-ignored`
to compare packed projection results and mixed placement with CPU scores.

### The whole model as a GPU graph

`--gpu-graph=on` runs every step of an LFM2 mixture-of-experts model on the graphics card, not only its experts. It is
off by default and needs `--gpu-mib`, a card with 32-lane subgroups (NVIDIA) and Vulkan.

```powershell
& $exe predict $blob --tokens=1,2,3 --count=8 --gpu-mib=5120 --gpu-graph=on
```

`--gpu-mib` limits the weights on the card, and is never exceeded. History, scratch space and the driver come on top, and
15% of the card stays free. What the limit leaves after everything else becomes slots for experts:

- **Every expert has a slot** (`lfm2.5:8b` from about 4,920 MiB): all weights load at the start, and a token is one
  submission.
- **Some have** (`lfm2.5:24b`): the host reads the router's scores in each layer and brings the missing experts from the
  file. They replace the experts used least. The engine keeps no copies, so the speed depends on the drive and on the
  memory Windows has left for its file cache.
- **Too few for one token, or another kind of model**: a message on standard error says why, and the usual path runs.

`--gpu-shared`, `--gpu-placement`, `--prefetch` and `--threads` do not change the graph. In its statistics, a model with
every expert on the card counts one hit for each expert and token.

Results differ from the processor's in the last bits, because sums run in another order. On prompts of up to 512 tokens the
ten best log-probabilities stayed within 0.0001. In longer texts two experts can score so nearly the same that the last bit
decides between them, and the results then move apart, by up to 0.8 in local comparisons. With the same experts chosen,
they stayed within 0.0001 at 2,048 tokens too.

The first run of a newly built program loads about 9 seconds slower, once, when it opens the card. Leave that run out of
measurements.

Start with `crates/executor/src/graph.rs`. Each shader in `crates/kernels/src/gpu/shaders` is tested against the
processor's function, and `crates/executor/tests/graph.rs` compares a whole small model.

### Expert placement experiments

With a GPU budget, `--gpu-placement=first` keeps the original first-admitted policy.
`--gpu-placement=prompt` ranks new candidates in a multi-token chunk by how many
tokens selected them. Ties prefer lower expert IDs. `--gpu-placement=prompt-cpu`
uses that ranking and computes cold expert rows on CPU before uploading selected
weights for later steps. Device hits always use GPU execution. Single-token steps
still fill free slots normally. Earlier chunks and earlier requests retain their
slots. These policies change admission only, leaving router scores and reduction
order intact. Use the same option on `tools/benchmark_local.py` to compare them.
Use `device_uploads` to count promotions even when the first computation is on CPU.

Experimental `--gpu-placement=adaptive` starts with the `prompt-cpu` policy. Every
eight single-token steps, each full layer can exchange one GPU entry for an expert
already in RAM. A candidate needs at least two more hits than the victim in the current
window and a lead of four points when current hits count twice and previous hits once.
It needs four current hits or two hits in both consecutive windows. This adds
no immediate file reads. A future request for an evicted expert may require one.
The window resets on a new sequence. `device_evictions` and `device_uploads` track churn.
A failed upload disables further promotions for that bank.

### Reading the phase profile

`predict` and `serve-tokens` return request-local `phases.prompt` and `phases.decode`.
One request is a distinct expert in one layer of a step. Row counters include all tokens using
that expert. Host hits, device hits and misses sum to requests. Read bytes are logical file reads.
`device_submissions` counts routed groups while `gpu_submissions` includes dense GPU passes.
GPU wait measures host time waiting for mapped results. Weight upload time measures host-side
buffer setup. Neither is shader duration. CPU expert time excludes the router, attention and
dense layers. Overlapping timers must not be added to estimate wall time.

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
message may precede alternating user and assistant messages ending with the user. Only greedy text
is supported. Tool calls, images, template delimiters inside messages and unsupported sampling
options are rejected. The request limit is 1 MiB. Use explicit context and completion limits.

The separate Python bridge binds to 127.0.0.1 and prints the selected port at startup. Supply a
fresh bearer credential via `VELUNE_CHAT_TOKEN`. Keep it private. Run from the engine directory.

```powershell
$env:VELUNE_CHAT_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
python tools/chat_server.py --engine $exe --model $blob --alias local-lfm2 --context 2048 --memory-mib 3000
```

Use an Authorization bearer header with the same credential on `GET /v1/models` and
`POST /v1/chat/completions`. Include `"model":"local-lfm2"` in the HTTP request and set
`"stream":true` for server-sent events. The bridge accepts one request at a time and starts a fresh
worker after idle expiry. It does not implement the installed provider's management endpoints.
Keep the installed provider in place while evaluating this separate bridge.

The bridge forwards optional `--threads 4` and `--prefetch 2` to the worker.
For a GPU build, `--gpu-mib 2048 --gpu-placement prompt-cpu` selects a packed
weight budget and admission policy. These settings apply at worker startup
and cannot be changed by individual chat requests.

### Comparing local runtimes

Use a release build and a local Ollama tag that points to the same model file. Close other inference sessions
first. The benchmark uses Python with psutil and runs the bundled tokenizer on loopback. Run from `engine/`.

```powershell
python tools/benchmark_local.py --server $server --model $blob --tag lfm2.5:24b --engine $exe --prompt $prompt --out $privateDirectory --rounds 3
```

Add `--arms 3000 --gpu-sweep` to collect a CPU reference and 1024, 2048, 4096 and 6144 MiB
GPU trials per round. GPU trials require sufficient measured NVML headroom, including a 15% device reserve and estimated overhead of one third of packed weight capacity (minimum 512 MiB). Skips and token mismatches are recorded. GPU readings
cover all activity on the device. An unavailable reading is distinct from measured zero use.
Use `--gpu-shared` to include shared feed-forward weights or `--prefetch off` to disable read-ahead.
Use a fresh output directory for each comparison.

### Optional local calibration

With one fixed engine arm, add `--arms 2000 --tune prefetch --rounds 3` to compare demand
reads and one to four readers. Alternatively use `--arms 2000 --tune threads --worker-counts 6 10 --rounds 3`.
Each round reverses the order of settings. Use the same GPU budget and placement as the target worker.
The tool estimates energy using Windows package 0 power samples and a single NVIDIA GPU energy counter.
Background activity contributes to both. The fastest valid median total time sets a 10% tolerance.
Within it the lowest median energy wins. Missing counters, fewer than three rounds, mismatched
output IDs, fallback or incomplete runs disqualify a setting. The default must qualify too.

To apply a result at startup, pass `--tuning path/to/selection.json` to `tools/chat_server.py`
with the same explicit memory budget and settings. The bridge checks the binary hash, model
filename, size and modification time, CPU count and budgets before applying a thread or reader
count. A null selection leaves the defaults intact. Recalibrate after changing hardware or power
mode. These measurements cover fresh predictions and may differ from sustained chat workloads.

The prompt file should contain the raw template and user text. Each trial requests 64 tokens with greedy decoding.
The default arms use automatic Ollama placement, CPU-only Ollama and CPU prediction at 3000 and 1000 MiB.
Add `--gpu-mib 256` to exercise GPU experts in a separate engine run. The benchmark skips Ollama arms
when estimated free memory would leave less than the host reserve, device reserve or 1 GiB of scratch.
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
python tools/compare_backends.py $blob --tokens tokens.json --engine $exe --server $server --backend cuda_v13=CUDA0 --backend vulkan=Vulkan1 --engine-option=--gpu-mib=4096 --out $privateDirectory
```

Compare warm results only, from one session: the first request to a server and other programs change them a lot.

### Comparing whole answers with Ollama

`tools/compare_total.py` times a whole answer from a cold start, in turn with Ollama: loading, reading the prompt and
generating. It empties the file cache before each run by reading another large file. `python tools/compare_total.py --help`
lists the options. A model larger than the free memory can bring the computer to a halt under Ollama, so save your work.

### Finding the cause of an error

An error names its category, then the place from the outside in: file, tensor, detail. For example
`UNSUPPORTED: model.gguf: tensor blk.3.ffn_up_exps.weight: encoding 41 is not known`. Search the source for the last
part to find the check that failed.

A wrong calculation is found the same way. `crates/executor/tests/tiny_model.rs` compares every stage of every layer with
the results of a second implementation, [tools/tiny_model.py](tools/tiny_model.py), and stops at the first difference.
[tools/check_tiny_with_llama.py](tools/check_tiny_with_llama.py) compares that second implementation with llama-server, so
the same misunderstanding cannot hide in both. It also checks the engine with weights packed by ggml.
For example, `2.expert_weights[0]` is the first expert weight in layer 2, so the cause is in `routed.rs`.
