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
