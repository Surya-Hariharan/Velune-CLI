# Velune CLI validation checklist

Windows • 28 December 2026 • Working tree based on 29c53b3b

This audit groups the implemented capabilities into seven practical levels. A checked item has passing evidence within the scope shown. The levels describe the CLI's support for tasks. Model quality and account access require separate evaluation.

## Results

| Scope | Passed | Failed | Skipped or excluded |
|---|---:|---:|---:|
| Python including integration reruns | 10,101 | 0 | 90 |
| Native CPU build | 96 | 0 | 0 |
| Native release build with GPU fixtures | 126 | 0 | 1 |

The first Python run had 9,977 passes, 10 failures and 122 skips. Reruns addressed shell discovery, terminal color settings, documentation links, command usage and UI snapshots. The totals use the latest result per test and replace module skips with the actual SQL, Docker and parser cases. Remaining skips include POSIX behavior, symlink privileges, platform-specific cases and a local MoE assessment. The two Rust configurations overlap, so their counts are separate.

The engine refused allocations under memory pressure. The fixture now treats 900 MiB as a ceiling and a deterministic planner test checks the exact reduced limit of 576 MiB. The runtime reserve stayed in effect. Both native configurations passed on rerun with more free memory. The release run included 19 opt-in GPU tests on an RTX 4060 Laptop GPU.

## Level 1 · Bare minimum

- [x] Launch, onboarding, help and quiet resource discovery. Exercise the Windows terminal with a controlled provider.
- [x] Validate provider selection, credential storage, redaction and error handling. Provider responses are simulated.
- [x] Navigate a project, search, read bounded file ranges and apply approved changes.
- [x] Check approvals, denied operations, workspace boundaries and command failures.

## Level 2 · Minimum

- [x] Test project instructions, folder-specific memory, shared user memory and trust removal. Run 25 CLI operations in two temporary roots.
- [x] Exercise indexing, stale index detection, repository tree and dependency graph.
- [x] Test model switches with different context limits and preserve the active selection when a connection fails.
- [x] Check command execution, streaming errors, cancellation and context limits.

## Level 3 · Average

| # | Task | Passing evidence |
|---|---|---|
| 1 | Detect project language, framework and package manager | Project tests |
| 2 | Allocate ports and detect conflicts | Two loopback servers and a rejected ownership mismatch |
| 3 | Start a frontend and backend | Live static frontend and Python API |
| 4 | Manage background jobs | Started and stopped both jobs |
| 5 | Read job output | Retrieved backend logs |
| 6 | Wait for readiness | Verified job ownership |
| 7 | Send GET, POST, PUT, PATCH and DELETE | Verified returned PostgreSQL state for each method |
| 8 | Inspect headers and cookies | Verified HttpOnly and redaction of the cookie value |
| 9 | Parse JSON, YAML, XML and CSV | Structured file tests |
| 10 | Connect databases | Disposable PostgreSQL and MySQL |
| 11 | Inspect schemas and run permitted queries | Live SQL connector tests |
| 12 | Manage containers | Disposable Docker container |
| 13 | Search documentation | Live Microsoft Learn and Context7 MCP searches |
| 14 | Interpret failures and stack traces | Diagnostic tests |
| 15 | Build, lint and check formatting | React, Vite and Tailwind build, Ruff and Rust checks |
| 16 | Recover and retry | Tool loop and process tests |

## Level 4 · Above average

- [x] Coordinate edits across files, validate ordered replacements, inspect combined diffs and handle conflicting rewinds.
- [x] Exercise batched calls and small context windows.
- [x] Test browser interaction in mobile and desktop layouts. Render a value from the live database in headless Edge.

## Level 5 · Good

- [x] Exercise goal tracking, verification retries, turn budgets, working directory continuity and redacted progress.

## Level 6 · Excellent

- [x] Save checkpoints, inspect plan status and resume with fresh workspace and approval checks.

## Level 7 · Phenomenal

- [x] Test abrupt termination, lock contention, in-flight actions and interrupted verification with controlled subprocesses.

## Command and integration coverage

- [x] 104 terminal help routes including the root in both the checkout and installed executable.
- [x] 58 slash handlers, 46 aliases and 127 palette options in both registries. The audit added 15 missing palette entries for plan status and resume, MCP and crash reports.
- [x] Live MCP management with Microsoft Learn, including restricting tools, disabling, re-enabling and removing a temporary registration. Live Context7 and browser checks.
- [x] Provider tool contracts with simulated responses and discovery coverage for 14 cloud providers. Local database and Docker runs used disposable resources.
- [ ] Exercise every possible command side effect on real accounts. Help rendering, handler binding and option matching establish reachability only.
- [ ] Confirm real cloud inference, billing, API keys and model switching against authenticated services. No configured cloud credentials were available.
- [ ] Verify account-backed apps such as Postman, Supabase, GitHub, GitLab, Figma, Sentry and Vercel live. MariaDB also needs a separate live server.
- [ ] Verify real-model CPU and GPU next-token agreement and large model inference. Native fixture tests do not measure throughput or model quality.

## Repeat the checks

Use a checkout with the development dependencies, tree-sitter grammars, qdrant-client, a Windows terminal, Git utilities on PATH and the engine toolchain. Run the Python and native suites sequentially with sufficient free RAM for the engine reserve. The browser and search switches enable external tools and network access.

~~~powershell
$env:PATH = "$pwd\.venv\Scripts;C:\Program Files\Git\usr\bin;$env:PATH"
Remove-Item Env:NO_COLOR -ErrorAction SilentlyContinue
$env:VELUNE_BROWSER_LIVE = "1"
$env:VELUNE_WEB_SEARCH_LIVE = "1"
python -m pytest -o addopts="" -q -rs --tb=short
Push-Location engine
$env:RAYON_NUM_THREADS = "2"
cargo fmt --all -- --check
cargo clippy --locked --workspace --all-targets --release --features gpu -j 1 -- -D warnings
cargo test --locked --workspace -j 1 --no-fail-fast -- --test-threads=1
cargo test --locked --workspace --release --features gpu -j 1 --no-fail-fast -- --test-threads=1
# On a discrete GPU with temperature readings, include the fixture tests
cargo test --locked --workspace --release --features gpu -j 1 --no-fail-fast -- --test-threads=1 --include-ignored --skip the_next_token_stays_the_same
Pop-Location
~~~

For the separate service run, provision disposable servers and follow the environment setup in `tests/test_sql_live.py` and `tests/test_docker_live.py`. Enable `VELUNE_SQL_LIVE` and `VELUNE_DOCKER_LIVE` only for those fixtures. Run `python -m pytest -o addopts="" -q -rs tests/test_sql_live.py tests/test_docker_live.py`. The two-folder, installed executable, documentation MCP and full-stack checks were separate smoke runs.
