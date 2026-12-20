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

Needs the Rust version in `rust-toolchain.toml` and, on Windows, the Visual Studio C++ build tools.

```sh
python scripts/build_engine.py    # from the repository root; Windows x64
```

Build output goes outside the source tree; set `VELUNE_ENGINE_DIR` to choose where.

## Test

```sh
cargo test -p velune-family-qwen35
```

Family tests read exported model headers:
`cargo run -p velune-service-catalog-tool -- headers --output DIR --model-store STORE`, then set
`VELUNE_CATALOG_HEADERS=DIR/headers`.

## Licence and credit

Based on the Magnitude inference engine by Magnitude AI Inc., which designed the streaming of experts from RAM and SSD.
Apache-2.0, with changes for Velune; see [NOTICE](NOTICE).
