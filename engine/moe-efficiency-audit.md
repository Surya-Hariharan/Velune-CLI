# MoE execution audit

Compared the local Velune working tree with Magnitude's inference engine
at checkout `ba5c8e927` on 2026-12-21. This is a source comparison.
The installed pacing binary predates the expert balancing code.

## What is shared

The comparison matched relative paths in Magnitude's `inference/engine`
and Velune's `engine/core`. It normalized CRLF and project names in
Rust, Seismic, CUDA, Metal, C++ and header sources. Counts exclude build
artifacts and do not establish runtime performance.

| Directory | Shared paths | Matching source | Magnitude only | Velune only |
| --- | ---: | ---: | ---: | ---: |
| kernels | 676 | 674 | 1 | 0 |
| kernels-cpu | 2 | 2 | 0 | 0 |
| executor | 327 | 269 | 2 | 1 |
| scheduler | 13 | 10 | 0 | 1 |
| cost-model | 16 | 14 | 0 | 0 |

The two differing kernel files are a CPU vision source and a shape test.
The missing kernel example is `kernel_h2h.rs`. The two executor-only files
upstream belong to the optional machine-line and tuning-survey features.
The executor differences include diagnostic and test surfaces. This review
did not establish equivalence of every executor difference or generated backend.

## Where a change can affect GPU work

1. The expert directory tracks reuse and selects eviction candidates in
   [directory/mod.rs](core/executor/src/experts/directory/mod.rs). The
   [prefetch watcher](core/executor/src/experts/watcher/prefetch.rs) already
   stages records. Check observed misses before adding another cache.
2. [ExpertLines::policy](core/cost-model/src/expert_lines.rs) requires
   eligible CPU measurements. [Residency::publish_lines](core/executor/src/experts/watcher/residency.rs)
   applies Velune's CPU cost adjustment after this eligibility check.
   The adjustment changes estimates for CPU work per expert and per extra
   row. The handshake, resident hits and transfer prices stay unchanged.
3. [The routed kernel](core/kernels/kernels/routed.seismic) matches upstream
   after line-ending normalization. It tries CPU miss counts and minimizes
   the larger of estimated CPU and GPU times. A price change can leave
   the winning count unchanged. With no misses, balancing has no work to move.
4. [Scheduler pacing](core/scheduler/src/owner.rs) can reduce average GPU
   activity by adding waits. A lower activity reading alone cannot establish
   fewer GPU joules per completed token.

## Evidence needed from the first comparison

Use one compatible local MoE file, matching context, prompt template,
sampling, output limit and model warm state. Run providers sequentially.
Record file identity, actual backend, cache residency, CPU-assigned misses
where exposed, output tokens, elapsed time, average device activity, peak
VRAM and GPU joules per output token. Treat unavailable counters as unknown.
Check that the Rust request did not fall back to Ollama. Inspect the outputs
for task correctness. One pair provides a smoke check only.

Report the relative activity reduction as `1 - Rust activity / Ollama activity`
and throughput retained as `Rust tokens/s / Ollama tokens/s` with positive
baselines. Include prompt processing in both timing windows. Measure exclusive
device use where possible. GPU counters include other processes and omit CPU
energy. A combined pacing and balancing run cannot attribute savings to
either feature individually.

## Local comparison tool

Run `python -m scripts.bench_moe D:\Ollama` from the repository environment
to preview the smallest local MoE and check the engine capability and saved
policy. Preview reads model headers and runs the binary's version command.
It sends no prompts. A live comparison requires a local Ollama server on
port 11434 and a matching single-weight manifest. Both `manifests` and
`manifests-v2` qualify if they directly reference the selected GGUF.
Multi-format indexes alone do not establish which file the server uses.

Adding `--run` opts into one request per backend with the same user message,
zero temperature and a 32-token ceiling. Use a strict balancing policy with
explicit memory caps, reserves and GPU cutoff. The tool refuses an occupied
Ollama server, checks the manifest digest, requests immediate unloading and
waits for an empty model list before starting Rust. It sends no retries.
Backend templates, context allocation and startup costs can differ. The
request timer includes model loading during the request and excludes Rust
server startup and model assessment. This is an end-to-end smoke comparison,
unsuitable for conclusions about steady-state decode speed.

Activity is the time-weighted maximum across visible GPUs. Windows under two
seconds or four samples have no activity estimate. VRAM is peak sampled total
usage on the busiest card by memory. Energy covers all visible devices when
counters work. Sampling at roughly 250 ms cannot enforce a hard limit.
In particular, cancelling the HTTP request cannot guarantee immediate
termination of work in Ollama. Do not run if transient overshoot is unacceptable.
