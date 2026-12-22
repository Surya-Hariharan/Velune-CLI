# Project origin and provenance

This document records the development history of Velune CLI as it appears in
this repository's Git history, tags, and [CHANGELOG.md](../CHANGELOG.md). It
only states what those records support. Nothing in the history has been
rewritten or backdated; the commits and tags are the primary record.

## Origin

- **Original author and maintainer:** Surya HA
  ([@Surya-Hariharan](https://github.com/Surya-Hariharan)).
- **Canonical repository:** <https://github.com/Surya-Hariharan/Velune-CLI>
- **First commit:** `7a2ff33` ("Initial commit"), 2026-05-22. As of
  2026-11-27, 649 of the 657 commits are authored by Surya HA; the rest are
  5 Dependabot commits and 3 GitHub Copilot coding-agent commits.
- **Public release files:** `0e48379` (2026-05-22) added CI, CONTRIBUTING,
  SECURITY, and CHANGELOG files.
- **License file:** the Apache-2.0 `LICENSE` first appears in commit `45c3974`
  (2026-06-20). Earlier commits do not contain a license file.
- **Package:** `velune-cli` on PyPI.

## Release history

The **Git tag** and **PyPI** columns state what exists today, as of the 0.10.0 release (2026-12-22), checked against `git tag` and the PyPI
JSON API (commands under [How to verify](#how-to-verify)). A dash means there is none. CHANGELOG headings carry their
own dates, which differ from the tag dates for a few early versions; both are listed where they differ. A version can
appear in the CHANGELOG, or in `velune/__init__.py`, without ever having been tagged or published.

| Version | Git tag | PyPI | Notes |
| --- | --- | --- | --- |
| 0.1.0 | - | - | CHANGELOG entry dated 2026-06-05, described as the initial public release; never tagged or published as this version |
| 0.5.0-beta | 2026-06-10 (CHANGELOG: 06-07) | - | More providers, `/optimus`/`/godly` modes, project-type detection |
| 0.6.0 | - | - | CHANGELOG entry (2026-06-12): provider health monitoring, health-aware routing, CI/CD pipeline; never tagged or published |
| 0.9.0-beta | - | - | CHANGELOG entry (2026-06-12): public beta; never tagged or published as this version |
| 0.9.0 | 2026-06-13 (CHANGELOG: 06-12) | 2026-06-12 | Consolidated AST parsing and council orchestrators |
| 0.9.1 | 2026-06-21 (CHANGELOG: 06-14) | 2026-06-21 | Stabilization and trust-recovery release |
| 0.9.2 | 2026-06-23 | 2026-06-23 | Lean default install with opt-in extras |
| 0.9.3-beta.1 | 2026-06-23 | 2026-06-23 (as `0.9.3b1`) | Instant startup, explicit on-demand cognition |
| 0.9.3 | - | - | CHANGELOG entry (2026-06-24): `/index` command rework; version bumped in code (`ae2422f`), never tagged or published |
| 0.9.3.1 | 2026-06-25 | 2026-06-25 | Patch release |
| 0.9.3.2 | - | - | Version bumped in code (`7b8a53e`) only; never tagged or published |
| 0.9.3.3 | 2026-06-26 | 2026-06-26 | Patch release |
| 0.9.3.4 | 2026-06-26 | 2026-06-26 | Patch release |
| 0.9.3.5 | - | 2026-06-27 | Published to PyPI and listed in the CHANGELOG, but never tagged in Git |
| 0.9.4 | 2026-06-28 | 2026-06-27 | Go launcher, Rust native module foundation, Repository Knowledge Graph |
| 0.9.5 | 2026-07-08 (lightweight tag) | 2026-07-08 | Resource Connector Framework |
| 0.9.6 | 2026-07-18 | 2026-07-18 | API-key lifecycle management, incremental repository cognition |
| 0.9.7 | 2026-07-31 | 2026-07-31 | Terminal zoom-lock investigation, REPL and packaging fixes |
| 0.9.8 | 2026-10-05 | 2026-10-05 | Install reliability: tested dependency floors, one-line installers, `velune doctor` rework |
| 0.9.9 | 2026-11-17 | 2026-11-17 | Database integrations, native orchestration engine (opt-in), Manual/Plan/Auto execution modes, local-model recovery, install lifecycle commands |
| 0.9.10 | 2026-11-18 | 2026-11-18 | Ask-first automatic updates, no more broken installs when updating a running Velune, `/council` freeze and background-load fixes |
| 0.9.11 | 2026-11-30 | 2026-11-30 | Task-based `/council` teams with skills and permission profiles, REPL rendering fixes, a `PATH` hint after pip installs |
| 0.9.12 | 2026-12-17 | 2026-12-17 | `VELUNE.md` project instructions, `/compact`, live task checklist, `/review` and `/security-review`, `!command`, read-only `delegate` subagents, piped input, opt-in web search, `/connect` for local models |
| 0.10.0 | 2026-12-22 | 2026-12-22 | Local-model reliability (tool calls, context windows, load times), file tools on more cloud providers, automatic local Docker connection, `/memory` and `/stats` redesign, `/rig`, faster indexing, experimental local MoE engine; `/council`, `/security-review` and `velune daemon` removed |

`v0.10.0` is the latest tag, GitHub Release and PyPI version (see the `[0.10.0]` section of the CHANGELOG).

## Architecture and feature milestones

Dates below are from the CHANGELOG and the first Git commit that added the
relevant code.

- **0.1.0:** Typer CLI; LangGraph council orchestrator
  (Planner, Coder, Reviewer, Synthesizer); repository cognition with
  tree-sitter, BM25, and a vector store; Ollama, LM Studio, llama.cpp,
  OpenAI, Anthropic, and HuggingFace adapters; git-backed transactional
  execution with rollback.
- **0.5.0-beta:** additional cloud providers; session-wide `/optimus` and
  `/godly` modes; project-type auto-detection.
- **0.6.0:** provider health monitoring and a layered CI pipeline.
- **0.9.2:** lean core install with `[rag]`, `[parsing]`, `[telemetry]`,
  `[git]` extras.
- **0.9.3-beta.1 / 0.9.3:** instant-startup REPL; repository cognition
  became user-driven (`/index`).
- **0.9.4:** optional Go launcher and Rust native module
  (`ext/go` first added 2026-06-27, commit `2be547e`); Repository Knowledge
  Graph and Repository Intelligence Engine.
- **0.9.5:** `velune/resources` connector framework (first added 2026-07-08,
  commit `a245505`): Docker, PostgreSQL, MySQL/MariaDB, Supabase.
- **0.9.6:** key-verification lifecycle, incremental repository cognition,
  and architectural convergence of the memory and context layers.
- **0.9.7:** `velune doctor` terminal-capability reporting.
- **0.9.8:** installation reliability (empirically tested dependency floors for the core and the extras,
  isolated one-line installers, a `velune doctor` that reports the environment and separates core from
  optional problems). Also in this release: the optional Go launcher and Rust module (added in 0.9.4, never shipped in
  the PyPI package) were removed to keep the repository pure-Python; live model catalogs for OpenAI, Anthropic,
  Gemini and Groq (retired models drop out automatically); inline Markdown
  rendering of tables, charts and Mermaid diagrams in the REPL; SQLite
  corruption quarantine with self-repair; a minimal, Claude Code-style chat
  surface; `/fork`, `/retry`, `/trace` and `/theme` commands; provenance files
  (AUTHORS, NOTICE, GOVERNANCE); and a documentation overhaul with tests that
  keep the command reference in sync with the code.
- **0.9.9:** the opt-in, experimental native orchestration engine (`velune native`, with an optional
  `--plan-review` mode; removed again after 0.9.10), local-model recovery, and the Manual/Plan/Auto
  execution modes.
- **0.9.10:** ask-first automatic updates (`[update] auto`), installers and updates that never replace a
  running Velune, and the `/council` freeze and background-load fixes.
- **0.9.11:** the fixed five-seat council was replaced by a skills-based
  agent swarm (`velune/swarm/`), unused commands and modules were removed, and the REPL's pickers and
  dashboard were fixed (see the CHANGELOG).

## Security milestones

- **0.1.0:** subprocess sandbox with write-path allowlists, cognitive
  firewall (prompt-injection detection), and secret scrubbing.
- **0.9.0-beta:** SSRF guard, `shell=True` blocking, and an architecture
  boundary check across the codebase.
- **0.9.1:** Windows PATH-hijack guard enforced; interpreter inline-code
  execution (`python -c`, `node -e`) blocked.
- **2026-07-18, `78f5e40`:** CodeQL clear-text-logging finding resolved.
- **2026-08-10, `9b6b6d3` and `4c56805`:** master passphrase file encrypted
  at rest; `cryptography` and `h2` dependency bumps.

Vulnerability reporting is described in [SECURITY.md](../SECURITY.md).

## How to verify

```bash
git log --reverse --format='%h %ad %an %s' --date=short   # full history
git tag --sort=creatordate --format='%(refname:short) %(creatordate:short)'
curl -s https://pypi.org/pypi/velune-cli/json | python -c "import sys,json; d=json.load(sys.stdin)['releases']; [print(v, min(f['upload_time'][:10] for f in fs)) for v,fs in d.items() if fs]"
```

Releases are produced by the tag-triggered workflow in
`.github/workflows/release.yml`, which checks that the tag matches the
package version before publishing to PyPI and creating the GitHub Release.

Authorship, licensing, and governance: [AUTHORS.md](../AUTHORS.md),
[NOTICE](../NOTICE), [GOVERNANCE.md](../GOVERNANCE.md).
