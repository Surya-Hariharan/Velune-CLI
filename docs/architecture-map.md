# Velune CLI architecture map

Snapshot of `main` at `9ee6ee8`, two commits after `v0.9.12`.

## What Velune is trying to solve

Velune is a terminal-based AI engineer for developers who want control over which model sees their work, what context survives between sessions, and which actions may change their project. A developer can connect a local model or choose a cloud provider, work in a repository without repeatedly explaining its structure, and see or approve changes where policy requires it. The project also serves developers who want the same workspace tools available to scripts or another MCP client. [README](../README.md) · [Usage guide](usage-guide.md) · [Project origin](project-origin.md)

The design has three practical consequences. Model selection and discovery are independent of most workspace tooling. Repository knowledge and conversational recall can contribute to an answer even when a model has no native tool support. Tool calls have an authorization path outside the model's prompt, so choosing a stronger model or a different team does not give it additional authority. [Model registry](../velune/models/registry.py) · [Prompt assembly](../velune/cli/handlers/prompt_context.py) · [Tool authorization](../velune/tools/base/tool.py)

## How the pieces connect

```mermaid
flowchart TD
    CLI["velune CLI / Typer"] --> Runtime["Workspace runtime and service container"]
    Runtime --> REPL["Interactive chat"]
    Runtime --> Headless["ask and run"]
    Runtime --> MCP["MCP stdio server"]
    REPL --> Context["Turn context assembly"]
    REPL --> Council["Council and review"]
    Headless --> Council
    MCP --> Council
    Context --> Model["Provider adapter"]
    Repo["Repository scanner, parser and incremental index"] --> Retrieval["Lexical, vector and graph retrieval"]
    Retrieval --> Context
    Repo --> Council
    Memory["Saved memories and past sessions"] --> Context
    Memory --> Headless
    Context --> Loop["Tool-calling loop"]
    Council --> Loop
    Loop --> Model
    MCP --> Gate["Permission gate and workspace boundary"]
    Loop --> Gate
    Gate --> Tool["Filesystem, Git, terminal, MCP and resource tools"]
    Tool --> Loop
    REPL --> Memory
    Tool --> Files["Workspace files"]
    Tool --> Journal["Turn journal"]
    Files --> Diff["/diff"]
    Journal --> Rewind["/rewind"]
```

The diagram shows the main data paths. Opening an MCP server here means exposing Velune over stdio. Outbound MCP tools can also appear inside an interactive turn. [MCP server](../velune/mcp/server.py) · [MCP client registry](../velune/mcp/registry.py)

## Entry points and outcomes

| Entry point | Call path and user-visible outcome |
| --- | --- |
| `velune` or `velune chat --session …` | Opens the same REPL in fullscreen or plain mode. The command registry owns aliases and dispatch. The conversation can be autosaved, resumed, searched, forked, exported, or recovered. [Entry point](../velune/cli/commands/chat.py) · [REPL](../velune/cli/repl.py) · [Session store](../velune/cli/sessions.py) |
| Freeform chat | Resolves a model and provider, handles mentions and prompt hooks, optionally compacts old messages, builds context, then streams a reply or runs a bounded tool loop. Tool results go back to the model and summarized activity survives in the conversation. [REPL](../velune/cli/repl.py) · [Tool chat](../velune/cli/handlers/tool_chat.py) · [Tool loop](../velune/orchestration/tool_loop.py) |
| `/plan` and approval | The plan manager tracks the draft, revision, and approval lifecycle. While drafting, the mode allows plan files in `.velune/plans/` and blocks ordinary mutations. Executing an approved plan still goes through the permission policy. [Plan flow](../velune/cli/handlers/plan_flow.py) · [Plans](../velune/permissions/plans.py) · [Policy](../velune/permissions/policy.py) |
| `/council`, `/review`, `/security-review` | Routes to a skill, permission profile, agents, stages, and a lead. The foreground run can show a plan, progress, and proposed or applied changes. Background council work and the review skill use read-only constraints. Review takes a working diff, branch, range, or path. [Council handler](../velune/cli/handlers/council.py) · [Review handler](../velune/cli/handlers/review.py) |
| `velune ask` | One-off council answer in Plan mode, including outside a project. Supports piped stdin and JSON. Where available it adds project instructions, a repository summary, and the same persistent memory retrieval used by chat. [Ask command](../velune/cli/commands/ask.py) |
| `velune run` | Headless council task entry. Defaults to Manual, with Plan for `--dry-run` and Auto for `--force`. Manual approvals require an interactive approver. The command supports piped input and JSON. Approved changes remain on disk if a run later fails. [Run command](../velune/cli/commands/run.py) · [Headless setup](../velune/swarm/setup.py) |
| `velune mcp serve` | Exposes selected tools, prompts, and higher-level operations such as asking a question, recalling memory, getting symbols, and estimating blast radius. The server supplies its own path validation and tool context. [MCP CLI](../velune/cli/commands/mcp.py) · [MCP server](../velune/mcp/server.py) |

## Main workflows in detail

### A developer's path through the product

1. Start Velune in a project and use `/connect` or the provider setup commands to select a model. Workspace trust, provider availability, and the selected model are separate pieces of state. [First session](usage-guide.md#1-first-session-on-a-new-project)
2. Ask a codebase question in chat. Project instructions, the repository index, recent dialogue, and relevant prior work can inform the reply. If one of those sources is cold or unavailable, the turn can proceed with the context it has. [Prompt context](../velune/cli/handlers/prompt_context.py)
3. Use `/plan` for a scoped proposal, or `/council` for a staged team. Watch the approvals and tool results as the task proceeds. Review the working diff or ask the review skill for findings. Use `/rewind` when the most recent turn's recorded file changes should be reversed. [Execution and review](usage-guide.md#3-choosing-how-much-velune-may-do)
4. Return to the project and resume the saved conversation or start a new one. Saved sessions restore the transcript. Persistent workspace memory and repository retrieval can inform a new transcript as well. [Sessions](../velune/cli/sessions.py) · [Memory retrieval](../velune/cli/handlers/prompt_context.py)

### Startup and terminal interaction

`pyproject.toml` maps the console script to `velune.main`. The main module builds a Typer app lazily and uses the registry to control what gets imported and which bootstrap level a command needs. `build_runtime` determines the workspace configuration and creates a fresh `ServiceContainer` and `LifecycleCoordinator`. Subsystem factories declare dependencies in their package's `subsystems.py`. The bootstrapper orders the factories and the lifecycle coordinator owns startup and shutdown of managed services. Tier 0 supplies providers, models, event bus and trace support. The REPL warms Tier 1 and probes hardware in the background. Full headless commands build Tier 1 before running their operation. Help and version bypass runtime construction. [Package configuration](../pyproject.toml) · [Main](../velune/main.py) · [Command registry](../velune/cli/registry.py) · [Runtime](../velune/core/runtime.py) · [Subsystem lists](../velune/kernel/modules.py)

The REPL is the integration point for prompt-toolkit input, the fullscreen host, plain output, keyboard navigation, pickers and themes, slash-command dispatch and turn state. Rich rendering supports streamed Markdown, tables, diagrams, math and diff fragments. The interaction layer also owns approvals, provider selection, cancellation, and display of background work. A UI behavior can differ between the text renderer, the fullscreen host, and the REPL state driving both. [Fullscreen](../velune/cli/fullscreen.py) · [Interactive host](../velune/cli/interactive/host.py) · [Streaming renderer](../velune/cli/stream_renderer.py) · [Slash dispatcher](../velune/cli/slash_dispatcher.py)

The bare entry point also drives initial onboarding. Workspace configuration supplies typed settings through `ConfigService` and `VeluneConfig`. Values provided by the selected TOML file take precedence, with `VELUNE_*` environment values and built-in defaults filling gaps. Workspace switches replace workspace-sensitive services through the container. [CLI startup](../velune/cli/app.py) · [Onboarding](../velune/cli/onboarding/logic.py) · [Config service](../velune/kernel/config.py) · [Workspace switching](../velune/cli/workspaces.py)

### Models, context, and the reply

The provider catalog describes 19 backends, including Ollama, llama.cpp, LM Studio and a configurable OpenAI-compatible endpoint. `ProviderRegistry` resolves endpoints and creates adapters lazily. `ModelCapabilityRegistry` tracks discovered or registered models, availability and capabilities. These answer different questions. A known model can be unavailable because its local server is stopped or because the provider has a credential problem. `/connect` leads users through local connection and recovery. Adapters translate common messages, tool definitions, streaming events and typed errors into provider-specific requests. A turn that started local stays local during fallback, and the REPL stops cross-provider fallback once tools have run. [Catalog](../velune/providers/catalog.py) · [Provider registry](../velune/providers/registry.py) · [Model registry](../velune/models/registry.py) · [Local connection](../velune/cli/handlers/local_connect.py) · [REPL](../velune/cli/repl.py)

For a chat turn, intent classification shapes the retrieval budget and depth. Context assembly combines system and project instructions, the prompt and conversation, hybrid code retrieval, recalled memory, and repository snapshot or drift notes. Independent retrieval sources can load concurrently. The assembler orders and deduplicates chunks and trims them against the model context budget. User-wide `~/.velune/VELUNE.md` and project-root `VELUNE.md`, `AGENTS.md`, and `CLAUDE.md` can supply instructions. Retrieved workspace text and memory can be framed as data, and deterministic authorization governs any subsequent tool call. Manual and automatic conversation compaction summarize older dialogue when the window fills. [Turn context](../velune/cli/handlers/prompt_context.py) · [Assembler](../velune/context/assembler.py) · [Instruction loader](../velune/context/instructions.py) · [Compaction](../velune/cli/handlers/compact.py)

`/mode normal|fast|max` sets the session's inference profile, including context and retrieval budgets. Manual, Plan, and Auto govern action authorization. Prompt caching is another independent path. Streaming and tool-loop inference use a provider-aware cache manager with concrete cache-control support for Anthropic. [Session modes](../velune/cli/modes.py) · [Execution policy](../velune/permissions/policy.py) · [Prompt cache adapters](../velune/context/cache/providers.py)

### Repository knowledge and persistent memory

Repository cognition scans the workspace with ignore and size rules, parses supported files using optional tree-sitter grammars or fallbacks, and builds a file and symbol snapshot. Subsequent analysis links imports, detects project type and architecture, and maps API connections where there is evidence. Incremental state tracks changed files and renames. The optional file watcher and Git-state loop drive downstream graph and pipeline refresh. The prompt gets a bounded read of fresh snapshot data and derived cache, with a cold-start index when needed. [Scanner](../velune/repository/scanner.py) · [Parser](../velune/repository/parser.py) · [Repository cognition](../velune/repository/cognition.py) · [API map](../velune/repository/api_mapper.py) · [Intelligence engine](../velune/intelligence/engine.py)

There are several routes from this data to an answer. The repo snapshot becomes a bounded architecture summary for chat and council. The retrieval planner chooses how much to lean on keyword, vector and graph signals, then the hybrid retriever merges and ranks hits. Code navigation can use indexed symbols and dependency information directly. The SQLite knowledge graph stores relationships separately and can supply recall or impact analysis. Repository change events help keep these views from drifting apart. [Context builder](../velune/repository/context_builder.py) · [Retrieval planner](../velune/retrieval/planner.py) · [Hybrid retriever](../velune/retrieval/hybrid.py) · [Code navigation](../velune/tools/code/navigate.py) · [Knowledge query](../velune/knowledge/query.py)

The conversation in progress lives in the REPL. `MemoryStore` holds explicit memories: project ones in the workspace database, user ones in a database shared by all projects. Episodic memory records sessions and turns in the workspace database, with secrets masked. Both are searched with SQLite full-text search; with the optional extra and Ollama, an embedding pipeline and LanceDB add search by meaning. Code vectors have a separate local Qdrant path. `MemoryLifecycleManager` records turns asynchronously and recalls memories, turns and the knowledge graph together. It leaves out the current session, and leaves out turns held with a local model unless only local models will see the result. [Memory registration](../velune/memory/subsystems.py) · [Memory store](../velune/memory/store.py) · [Recorded turns](../velune/memory/tiers/episodic.py) · [Recall and health](../velune/memory/lifecycle.py)

### Council, delegation, and permission enforcement

The council router takes a task and library of skills and profiles. It validates the model's proposed plan, constrains roles and permissions to the library, arranges stages, and schedules the lead last. The runner budgets time, calls and tokens, limits concurrency, and passes earlier findings to later stages. The built-in skills are coding, planning, review and research. Role-specific models are optional. The ordinary chat tool `delegate` is a smaller workflow using a bounded, read-only tool registry with no recursive delegation. [Router](../velune/swarm/router.py) · [Skill library](../velune/swarm/library.py) · [Run and budgets](../velune/swarm/run.py) · [Agent](../velune/swarm/agent.py) · [Delegate tool](../velune/tools/delegate.py)

Council outputs can be an answer, a proposed diff, a report of applied file changes, or a diagram. A requested file output is downgraded to a diff when the run has no permitted tool-capable writer. The lead's result determines the run's status. Individual agent statuses and paths actually touched are reported separately. [Run outcome](../velune/swarm/run.py) · [Run store](../velune/swarm/store.py) · [Outcome rendering](../velune/cli/display/swarm_view.py)

A tool describes the actions it intends to take. The shared execution helper checks those actions with the permission gate and supplies a scoped boundary before running the tool and its hooks. Policy evaluates the execution mode, target, risk and grants. Connector and MCP calls contribute extra scope and impact information. Manual typically asks for mutations. Auto permits ordinary in-workspace actions and still gates sensitive cases. Plan distinguishes drafting from execution after approval. Workspace trust controls whether project-supplied extensions are activated. [Tool authorization](../velune/tools/base/tool.py) · [Gate](../velune/permissions/gate.py) · [Policy](../velune/permissions/policy.py) · [Workspace trust](../velune/core/trust.py)

File mutations use bounded reads, path and conflict checks, and atomic writes where applicable. `/diff` shows Git's unstaged working-tree diff. The REPL separately uses turn journals so `/rewind` can restore recorded file state even for untracked files and can skip a file changed by the user since the agent's turn. External effects, process side effects, and irreversible journal entries have different recovery limits. Managed process execution restricts invocation and the child environment. OS isolation requires the optional Docker sandbox and its own configuration. [Mutation and journal](../velune/tools/filesystem/mutation.py) · [Diff and rewind handlers](../velune/cli/handlers/git.py) · [Execution sandbox](../velune/execution/sandbox.py) · [Filesystem guide](filesystem-tools.md) · [Security model](../SECURITY.md)

### Integration, state, and maintenance

`ResourceManager` discovers and connects supported resources and wraps operations in the common authorization helper. Capability manifests let the session expose relevant model-facing tools. Docker tracks ownership of managed resources. SQL connectors expose schema, queries and bounded transactions with their own checks. HTTP has scoped environments, authentication, collections, assertions, OpenAPI and network policy. Process jobs use the shared job-supervision layer. MCP adds client transports and a separately scoped server interface. Declarative plugins and hooks can contribute commands, skills, hooks and MCP configuration where workspace trust permits it. [Resource manager](../velune/resources/manager.py) · [Dynamic tools](../velune/resources/tools.py) · [Docker](docker.md) · [Database](database.md) · [HTTP](http.md) · [MCP](mcp.md) · [Plugin manager](../velune/plugins/manager.py)

Workspace `.velune/` holds repository caches, graph and workspace-facing state. Velune's OS app-data root holds workspace-specific cognitive SQLite and vector storage, traces, council run records and lifecycle state. Home `~/.velune/` holds user-facing configuration, session JSON and autosaves, histories and preferences. Credentials have their own storage path and encryption or keyring handling. Usage and cost accounting are local. Choosing cloud inference or a network integration can transmit selected context to the configured service. [Data inventory](data-inventory.md) · [Storage paths](../velune/core/paths.py) · [Session store](../velune/cli/sessions.py) · [Keystore](../velune/providers/keystore.py) · [Local usage](../velune/telemetry/usage_tracker.py)

`doctor` checks the runnable installation and optional capabilities. Backup and recovery handle user state. Update, repair and uninstall have installation ownership and safety checks. Automatic updates default to asking, with application deferred until session exit. Purge is a separate data operation with its own preview and explicit category selection. The distribution is a pure Python wheel with selective extras. A tag triggers CI and verified build artifacts before PyPI Trusted Publishing and GitHub Release creation. [Doctor](../velune/cli/commands/doctor.py) · [Recovery archive](../velune/recovery/archive.py) · [Lifecycle](lifecycle.md) · [CI](../.github/workflows/ci.yml) · [Release](../.github/workflows/release.yml)

## Where to trace a change

| Area | Owning source | Behavioral evidence |
| --- | --- | --- |
| Startup, configuration, task lifetime | [Core](../velune/core) · [Kernel](../velune/kernel) · [Event bus](../velune/events.py) · [Hardware](../velune/hardware) | [Runtime wiring](../tests/test_runtime_wiring.py) · [Background warm-up](../tests/test_background_load.py) · [Exit lifecycle](../tests/test_runtime_exit_lifecycle.py) |
| Terminal UI and session workflow | [CLI](../velune/cli) | [Terminal journeys](../tests/tui/test_journeys.py) · [Rendering tests](../tests/rendering) · [Session archive](../tests/test_session_archive.py) |
| Models, credentials, and local setup | [Providers](../velune/providers) · [Models](../velune/models) | [Connect journey](../tests/test_connect_inline_integration.py) · [Local recovery](../tests/test_local_model_recovery.py) · [Credential persistence](../tests/test_credential_persistence.py) |
| Prompt and recall | [Context](../velune/context) · [Cognition](../velune/cognition) · [Memory](../velune/memory) | [Reply journeys](../tests/test_reply_journeys.py) · [Ask memory parity](../tests/test_ask_memory_parity.py) · [Persistence integration](../tests/integration/test_memory_persistence.py) |
| Repository and retrieval | [Repository](../velune/repository) · [Intelligence](../velune/intelligence) · [Knowledge](../velune/knowledge) · [Retrieval](../velune/retrieval) | [Index freshness](../tests/test_index_freshness.py) · [Multilanguage journey](../tests/test_multilang_e2e.py) · [Retrieval planning](../tests/test_retrieval_planner.py) |
| Agent execution and change review | [Swarm](../velune/swarm) · [Orchestration](../velune/orchestration) · [Permissions](../velune/permissions) · [Execution](../velune/execution) · [Tools](../velune/tools) | [Council journeys](../tests/tui/test_council_journeys.py) · [Filesystem journey](../tests/test_agent_filesystem_e2e.py) · [Execution mode policy](../tests/test_permission_policy.py) |
| External tools and extensions | [Resources](../velune/resources) · [MCP](../velune/mcp) · [Hooks](../velune/hooks) · [Plugins](../velune/plugins) · [Git hosting integration](../velune/integrations) | [Dynamic tool loop](../tests/test_dynamic_tool_loop.py) · [MCP server integration](../tests/integration/test_mcp_server.py) · [Plugin lifecycle](../tests/test_plugin_lifecycle.py) |
| Operational visibility | [Observability](../velune/observability) · [Proactive checks](../velune/proactive) · [Telemetry](../velune/telemetry) | [Tool traces](../tests/test_tool_chat_tracing.py) · [Health alerts](../tests/test_proactive_watcher_health_alerts.py) · [Usage lifecycle](../tests/test_usage_tracker_lifecycle.py) |
| Installation, packaging, state recovery | [Lifecycle](../velune/lifecycle) · [Recovery](../velune/recovery) · [Installers and build scripts](../scripts) | [Lifecycle contract](../tests/test_lifecycle_contract.py) · [Installer checks](../tests/test_installer_preflight.py) · [Release artifacts](../tests/test_release_artifacts.py) |

### What the diagnostics show

| Surface | Information it exposes |
| --- | --- |
| `/index status` and `/memory` | Repository index progress and cache details, or a browser for what Velune remembers. They diagnose different inputs to the same prompt. [Index handler](../velune/cli/handlers/cognition.py) · [Memory handler](../velune/cli/handlers/memory.py) |
| `/context`, `velune context`, and `velune retrieval trace` | Current chat context utilization, a workspace-level report, and the retrieval stages and hits for a query, respectively. [Chat context](../velune/cli/repl.py) · [Workspace report](../velune/cli/commands/context.py) · [Retrieval trace](../velune/cli/commands/retrieval.py) |
| `/stats` and `/rig` | Counters for the current conversation, and a live reading of this computer's hardware and runtime. Neither uses the network. [Counters](../velune/cli/session_stats.py) · [Hardware reader](../velune/hardware/rig.py) |
| `/trace`, `/jobs`, and `/dashboard` | Recent execution events, active or completed jobs, and a session and runtime overview. Trace data comes from the workspace sink. Jobs and alerts are supervised in the running process. [Trace sink](../velune/observability/trace_sink.py) · [Job registry](../velune/core/task_registry.py) · [Dashboard](../velune/cli/display/dashboard.py) |

## Evolution and scope

The repository records development from May 2026. The project grew from a multi-model terminal assistant with repository indexing and a fixed council into a pure Python runtime with task-based teams. Along the way, startup work moved off the first-prompt path, integrations gained a shared connector and authorization model, and installation became a tested lifecycle. The latest tagged release added everyday workflows such as project instructions, compaction, review, delegation, local connection and stdin. The two commits after the tag removed the placeholder daemon, unused lineage memory, and unreachable paths. The active memory model on this checkout is working, episodic and semantic. [Project origin](project-origin.md) · [Changelog](../CHANGELOG.md)

This map uses the current tracked tree and Git history. The baseline contains 938 tracked files and 860 Python files across runtime, tests and scripts. All tracked files were inventoried and all tracked Python files were scanned structurally. Main workflows were followed through entry points, owning implementations and representative tests. Generated workspace state, credential contents and installed dependency source are outside that review. The map records intended behavior where it is supported by the code and points to tests for the corresponding contracts.

The test suite isolates home, app data, and credential storage before importing the application. It uses deterministic backend fakes for most journeys. Its Windows terminal harness starts the real CLI inside a pseudo-terminal and checks screen output and key-driven interactions. The CI matrix covers Windows, macOS, and Linux across Python 3.10–3.14 and exercises fresh wheel installation, dependency floors and one-line installers. Live provider and resource behavior requires the corresponding external service. [Test sandbox](../tests/conftest.py) · [Terminal harness](../tests/tui/README.md) · [CI](../.github/workflows/ci.yml)
