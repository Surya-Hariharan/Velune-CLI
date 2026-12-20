# Engine architecture

**A Rust inference engine built on Seismic, with reusable library and serving interfaces.**
The engine owns inference behavior; Seismic owns numerical compilation and physical
execution. Standard and model libraries connect the two through typed programs.

## System structure

```mermaid
flowchart TD
    A[Embedded application] --> E[Engine]
    H[HTTP / SSE] --> C[Chat preparation and streaming]
    C --> E
    E --> M[Model programs]
    M --> L[Seismic standard library]
    M --> S[Seismic compiler and runtime]
    L --> S
    S --> B[CPU / Metal / CUDA / Vulkan]
```

| Owner | Responsibility |
| --- | --- |
| Chat and transport | Templates, tokenization, media preparation, semantic parsing, and protocol framing |
| Engine service | Admission, batching, fairness, capacity negotiation, and request lifecycle |
| Generation | Accepted token history, sampling intent, grammar progress, output credit, and recovery |
| Model execution | Artifact interpretation, architecture composition, packed inputs, and tentative sequence advances |
| Logical state | History visibility, sharing, checkpoints, forks, and commitment |
| Seismic libraries | Portable numerical operations, model equations, and backend lowerings |
| Seismic toolchain | Checking, composition, resource analysis, optimization, code generation, and physical execution |

## Governing principles

- **Preserve inference meaning.** Model numerics, state transitions, generation, and
  public behavior do not depend on which backend runs the model.
- **Author computation once.** Numerical programs supply semantics and the inputs
  for checking, bindings, resource analysis, and compilation.
- **Keep hardware below the model.** Model programs express dataflow and precision;
  backend implementations own hardware mechanisms.
- **Separate policy from mechanism.** The engine decides residency, admission, and
  acceptance; Seismic executes explicit work and retains resources safely.
- **Compose without execution barriers.** Library and model boundaries preserve
  meaning while allowing fusion and reusable native submission plans.
- **Treat lifetime as part of correctness.** Submitted work, accepted state, and
  published output have distinct ownership and transition points.
- **Make performance explainable.** Resource accounts, native observations, and
  enclosing service measurements retain their scope and conditions.
- **Support embedding and deployment.** Local library use shares the production
  execution path without implicitly starting a server or scheduler.

## Documentation ownership

| Document | Scope |
| --- | --- |
| [Engine overview](core/overview.md) | Inference owners, interfaces, and request lifecycle |
| [Seismic overview](seismic/overview.md) | Language, libraries, compiler, and execution architecture |
| [Precision](precision.md) | Error model, composition assumptions, storage-resolution yardsticks and numerical admission |
| [Native tuning](tuning.md) | First-load search, time allocation, numerical coverage, selection and reuse |
| [Device topology](device-topology.md) | The machine model: graph, discovery, reported values, status samples and how work on it is measured |

These documents describe the intended architecture. Each owns the contracts in its own area.
