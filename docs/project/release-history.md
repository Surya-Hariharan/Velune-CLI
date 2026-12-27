# Release history

*Every version, and where the project comes from.*

## Origin

| | |
| --- | --- |
| Author and maintainer | Surya HA ([@Surya-Hariharan](https://github.com/Surya-Hariharan)) |
| Official repository | <https://github.com/Surya-Hariharan/Velune-CLI> |
| Official package | [`velune-cli` on PyPI](https://pypi.org/project/velune-cli/) |
| First commit | `7a2ff33`, 2026-05-22 |
| License file added | `45c3974`, 2026-06-20 (Apache-2.0) |

## Versions

A dash means there is none. Some early versions were written in the changelog but never tagged or published. Where the changelog has a different date, both are shown.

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
| 0.9.13 | 2026-12-22 | 2026-12-22 | Local-model reliability (tool calls, context windows, load times), file tools on more cloud providers, automatic local Docker connection, `/memory` and `/stats` redesign, `/rig`, faster indexing, experimental local MoE engine; `/council`, `/security-review` and `velune daemon` removed |
| 0.9.14 | 2026-12-27 | 2026-12-27 | Bundled native engine, project sessions, workspace MCP tools, NVIDIA Build model discovery, Supabase and MariaDB connections |

`v0.9.14` is the latest version. Every change is in [CHANGELOG.md](../../CHANGELOG.md).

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

## Check it yourself

```bash
git log --reverse --format='%h %ad %an %s' --date=short
git tag --sort=creatordate --format='%(refname:short) %(creatordate:short)'
```

The published versions are listed on [PyPI](https://pypi.org/project/velune-cli/#history). Releases are made by `.github/workflows/release.yml`, which checks that the tag matches the version.

## Related

[AUTHORS.md](../../AUTHORS.md) · [GOVERNANCE.md](../../GOVERNANCE.md) · [Status and license](overview.md#status)
