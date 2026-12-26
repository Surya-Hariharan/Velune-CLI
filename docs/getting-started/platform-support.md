# Platform support

*Which systems and Python versions Velune runs on.*

## Systems

| Platform | Status |
|---|---|
| Windows 10/11, x86-64 | **Tested** in CI |
| macOS, Apple Silicon (arm64) | **Tested** in CI |
| Linux, x86-64, glibc (Ubuntu, Debian, Fedora, …) | **Tested** in CI |
| Linux, arm64, glibc | Not tested. Prebuilt wheels exist for the core dependencies. |
| macOS, Intel (x86-64) | **Unverified.** In our lock file (`uv.lock`) the `cryptography` release has no macOS x86-64 wheel, so the install may need a Rust toolchain. We have not checked what PyPI currently offers. The installer does not block it. The optional `[rag]` extra is unavailable. |
| Alpine / other musl Linux | Not tested. Prebuilt wheels exist for the core dependencies. |
| WSL 2 | Not tested separately; treated as Linux. |
| **Windows on ARM64** | **Unsupported.** The installer stops before downloading anything. Required dependencies (`cryptography`, `tiktoken`) publish no Windows ARM64 wheels, so an install would need a Rust and C++ build toolchain. |
| 32-bit systems, BSD, other architectures | **Unsupported.** The installer stops before downloading anything. |

## Bundled Rust engine

The next release includes the engine in Windows x64, Linux x64 (glibc 2.35 or newer)
and Apple Silicon (macOS 11 or newer) wheels. Install Velune normally. Run
`velune-engine version --json` to check the installed worker without loading a model.
Source installs and the portable wheel provide the Python CLI without the executable.

Run `velune-engine system --json` to see available memory, CPU workers, and Vulkan
candidates without starting a model. Use `/connect velune-engine` for local LFM2 MoE chat.
The CLI requests guarded GPU placement or CPU streaming. The macOS build uses CPU only.
GPU acceleration requires a supported discrete Vulkan device with fixed 32-lane subgroups
and working telemetry. NVIDIA uses NVML. Linux AMD monitoring is experimental and
has only been tested with simulated sensors. Unsupported GPUs can use the CPU path.
No model files, GPU drivers or background services are installed.

An existing server installation or `VELUNE_ENGINE_DIR` keeps its provider selection.
An explicit absolute `VELUNE_NATIVE_ENGINE` path takes priority over both.
The `velune-engine` command runs the Rust executable directly. For model inference,
use `--profile=portable` to request the same safeguards as native CLI chat.

## What the words mean

| Status | Meaning |
| --- | --- |
| **Tested** | Automated tests install and run it for every change |
| **Not tested** | It should work, because ready-made packages exist, but no automated test covers it |
| **Unverified** | We found a gap that could make the install fail, and have not confirmed either way |
| **Unsupported** | The installer refuses to run |

None of these is a guarantee.

## Python

Python 3.10 to 3.14 (CPython). The installer brings its own Python, so you need none. On the tested platforms no compiler is needed.

## Related

[Installation](installation.md) · [Optional extras](optional-extras.md)
