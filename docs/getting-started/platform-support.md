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

Since version 0.9.14, Velune includes its engine in the packages for Windows x64, Linux x64 (glibc 2.35 or newer) and Apple Silicon (macOS 11 or newer). It is experimental and runs LFM2 mixture-of-experts models from your Ollama folders. Installing from source or on another platform gives you Velune without the engine.

| Task | Command |
| --- | --- |
| Check that it is installed | `velune-engine version --json` |
| See your memory, processor and graphics cards | `velune-engine system --json` |
| Use it in chat | `/connect velune-engine` |

It can use a separate graphics card through Vulkan if Velune can read the card's temperature and memory. Otherwise it uses the processor, and on macOS it always does. NVIDIA cards are supported. AMD cards on Linux are experimental and have not been tested on real hardware.

It installs no models, drivers or background services.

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
