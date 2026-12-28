# Contributing to Velune CLI

*Development setup, how to add providers/commands/agents, and the review
process.*

> **Important:** For anything larger than a small fix, open an issue first
> to discuss scope before writing code.

---

## Contents

- [Development setup](#development-setup)
- [Running tests and linting](#running-tests-and-linting)
- [How to add a new cloud provider](#how-to-add-a-new-cloud-provider)
- [How to add a new top-level CLI command](#how-to-add-a-new-top-level-cli-command)
- [How to add a new slash command](#how-to-add-a-new-slash-command)
- [How to add an agent skill or permission profile](#how-to-add-an-agent-skill-or-permission-profile)
- [Pull request checklist](#pull-request-checklist)
- [Commit message format](#commit-message-format)
- [Code style](#code-style)
- [Reporting bugs](#reporting-bugs)
- [Review expectations](#review-expectations)
- [Licensing of contributions](#licensing-of-contributions)
- [Code of conduct](#code-of-conduct)

---

## Development setup

Velune CLI supports Python 3.10 to 3.14. For the module layout, bootstrap
sequence and extension points, read [docs/project/development.md](docs/project/development.md)
before your first change.

```bash
git clone https://github.com/Surya-Hariharan/Velune-CLI.git
cd Velune-CLI

python -m venv .venv
source .venv/bin/activate          # macOS / Linux
.venv\Scripts\activate             # Windows

pip install -e ".[dev]"
```

`[dev]` installs `ruff`, `pyright`, `pre-commit`, `pip-audit`,
`bandit[toml]`, `build`, `twine`, `pytest`, `pytest-asyncio`,
`pytest-timeout`, and the pseudo-terminal helpers used by `tests/tui`
(`pywinpty` on Windows, `ptyprocess` elsewhere, and `pyte`). `pre-commit` and
`pip-audit` are left out on Python 3.10. CI also installs the optional extras
(`pip install -e ".[all,dev]"`) so that every feature is tested.

`uv.lock` pins the exact resolved dependency graph (versions + hashes) on top
of `pyproject.toml`'s version floors, so a dev machine, CI, and a release
build all resolve identically instead of drifting on "whatever's newest
today". CI's `Verify lockfile reproducibility` step (`uv lock --check`) fails
the build if the two have gone out of sync. If you change a dependency in
`pyproject.toml`, regenerate the lock in the same commit:

```bash
pip install uv   # or: pipx install uv
uv lock          # regenerate; never edit uv.lock by hand
uv lock --check  # what CI runs; exits non-zero if the lock is out of date
```

Optionally, install the pre-commit hooks so the checks run automatically on
`git commit` (ruff --fix, ruff-format and pyright on `velune/`,
trailing-whitespace, end-of-file-fixer, check-yaml, check-added-large-files,
check-merge-conflict, detect-private-key, and a refresh of the local code graph):

```bash
pre-commit install
```

The pre-commit hook scans staged changes for secrets when Gitleaks is on your
`PATH`. Install the pre-push stage as well to scan the outgoing commit range:

```bash
pre-commit install --hook-type pre-push
```

Both hooks use [Gitleaks](https://github.com/gitleaks/gitleaks#installing) and
redact values in their output. When Gitleaks is unavailable, the hooks warn and
skip. GitHub push protection and the CI secret scan remain enabled.

Verify the install:

```bash
velune --version
velune doctor
```

---

## Running tests and linting

```bash
# Quick run
pytest -q

# Full suite, verbose
pytest tests/ -v

# Lint (must pass before merging)
ruff check velune/
ruff format --check velune/

# Type check (blocking — CI runs pyright, not mypy)
pyright velune/

# Coverage (needs `pip install pytest-cov`, which [dev] does not include)
pytest tests/ --cov=velune --cov-report=term-missing -q
```

If you change the Rust engine in `engine/`, run its `cargo` checks too. They are listed in
[docs/project/development.md](docs/project/development.md#check-your-change). CI runs them on
Windows, Linux and macOS.

After your last change, update the local code graph. The file it writes,
`docs/code-graph.html`, is ignored by git (see [AGENTS.md](AGENTS.md)):

```bash
python scripts/update_code_graph.py
python scripts/update_code_graph.py --check
```

Real-terminal (PTY) journeys live in `tests/tui` (`pytest tests/tui`, about 5 minutes; see
`tests/tui/README.md`); skip them in the fast loop with `pytest -m "not tui"`. Tests must never
touch real credentials or providers: use `tests/http_fakes.py` (`install_mock_transport`,
`isolate_keystore`) and `tests/fake_ollama.py` (a loopback Ollama stand-in) rather than the network.
Format only the files you change (`ruff format <files>`), not whole directories.

All of `ruff check`, `ruff format --check`, `pyright`, and `pytest` must
pass before a PR will be merged — see `.github/workflows/ci.yml` for exactly
what CI runs.

---

## How to add a new cloud provider

This example adds a fictional **Nebula** provider. Velune CLI ships 19 provider
adapters under `velune/providers/adapters/` you can use as references
(`together.py` and `fireworks.py` are good OpenAI-compatible examples;
`anthropic.py` and `google.py` talk to their own APIs).

### Step 1 — Create the adapter

`velune/providers/adapters/nebula.py`

If the API is OpenAI-compatible, inherit from `OpenAIProvider`, and set the
address, `provider_id` and `list_models`:

```python
from velune.core.types.model import CapabilityLevel, ModelDescriptor
from velune.providers.adapters.openai import OpenAIProvider

NEBULA_MODELS: list[ModelDescriptor] = [
    ModelDescriptor(
        model_id="nebula-large",
        provider_id="nebula",
        display_name="Nebula Large",
        context_length=128000,
        capabilities={
            "coding": CapabilityLevel.ADVANCED,
            "reasoning": CapabilityLevel.ADVANCED,
        },
        is_local=False,
        cost_per_1k_tokens=0.003,
    ),
]


class NebulaProvider(OpenAIProvider):
    def __init__(
        self, api_key: str | None = None, base_url: str = "https://api.nebula.example/v1"
    ) -> None:
        super().__init__(api_key=api_key, base_url=base_url)

    @property
    def provider_id(self) -> str:
        return "nebula"

    async def list_models(self) -> list[ModelDescriptor]:
        return await self._reconciled(NEBULA_MODELS)
```

`_reconciled` checks your list against the models the service offers now. The base
class reads the key saved under `provider_id`, so never fall back to another
provider's key.

If the API is not OpenAI-compatible, inherit from `ModelProvider`
(`velune/providers/base.py`) directly, as `anthropic.py` does.

### Step 2 — Create the discovery class

`velune/providers/discovery/nebula.py`

```python
from velune.providers.discovery._adapter import AdapterDiscovery


class NebulaDiscovery(AdapterDiscovery):
    """The Nebula models the configured key can use."""

    provider_id = "nebula"
    adapter_name = "NebulaProvider"
```

Then import it and add it to the list in `ModelDiscoveryScanner._build_discoverers()`
(`velune/providers/discovery/scanner.py`). Without that, its models never appear.

If you write a discoverer by hand, read the key inside `discover()`, set `last_error`
when the listing fails (never return a curated list as if it were live), and tag models
with a registered `provider_id`.

### Step 3 — Register in the provider registry

`velune/providers/registry.py` → `_KEYED_PROVIDERS`

```python
_KEYED_PROVIDERS = {
    ...
    "nebula": "NebulaProvider",
}
```

The adapter module must have the same name as the provider id. A provider that needs
more than a key gets its own factory in `_register_default_providers()`.

### Step 4 — Add display metadata

`velune/providers/catalog.py` → `_PROVIDERS` tuple

This is the single source of truth for provider display metadata (name,
description, free tier, key URL). Velune refuses to start if the catalog and the
registry disagree:

```python
ProviderMeta(
    id="nebula",
    display_name="Nebula",
    description="Fictional example cloud provider for this walkthrough.",
    requires_key=True,
    free_tier=False,
    key_label="Nebula API key",
    get_key_url="https://dashboard.nebula.example/api-keys",
    env_var=PROVIDER_ENV_VARS.get("nebula"),
),
```

### Step 5 — Add the key variable and the key check

`velune/providers/keystore.py` → `PROVIDER_ENV_VARS` dict

```python
PROVIDER_ENV_VARS: dict[str, str] = {
    ...
    "nebula": "NEBULA_API_KEY",
}
```

`velune/providers/validation.py` → `_LIST_SPECS` and `_VALIDATORS`

```python
# in _LIST_SPECS: a free request that fails when the key is wrong
"nebula": _ListSpec("Nebula", "https://api.nebula.example/v1/models"),

# below it
_validate_nebula = _make_list_validator("nebula")

# in _VALIDATORS
"nebula": _validate_nebula,
```

The shared helpers classify HTTP errors, so a 403, a timeout or a 5xx is never reported
as an invalid key. If Nebula's keys have a recognizable start, also add the pattern to
`velune/core/redaction.py` so that they are masked in logs. To include the provider in
background health checks, add its id to `standard_providers` in
`velune/providers/health_monitor.py`.

### Step 6 — Add cost data

`velune/telemetry/token_tracker.py` → `PROVIDER_COSTS` dict

`cost_per_1k_tokens` on the model is used first. Use this table for models whose
descriptor has no price:

```python
PROVIDER_COSTS: dict[str, dict[str, float]] = {
    ...
    "nebula": {
        "nebula-small": 0.0005,
    },
}
```

### Step 7 — Write tests

A key saved in the credential store beats an environment variable, so a test that only sets
`NEBULA_API_KEY` can pick up a developer's real saved key. Isolate the store first
(`tests.http_fakes.isolate_keystore(monkeypatch, tmp_path)`) and route HTTP through
`install_mock_transport`.

There's no single canonical `test_providers.py`. Copy the pattern from the closest file:

| To test | See |
| --- | --- |
| Catalog, key variable, validator and registry entries | `tests/test_new_providers.py` |
| The live model list | `tests/test_provider_live_reconcile.py` |
| Errors become the right types | `tests/test_provider_error_typing.py` |
| Tool calls | `tests/test_cloud_tool_contract.py` |

```python
async def test_nebula_discovery_skips_without_key(monkeypatch, tmp_path):
    isolate_keystore(monkeypatch, tmp_path)
    from velune.providers.discovery.nebula import NebulaDiscovery
    assert await NebulaDiscovery().discover() == []

async def test_nebula_discovery_returns_models(monkeypatch, tmp_path):
    isolate_keystore(monkeypatch, tmp_path)
    monkeypatch.setenv("NEBULA_API_KEY", "test-key")
    install_mock_transport(
        monkeypatch,
        lambda request: httpx.Response(200, json={"data": [{"id": "nebula-large"}]}),
    )
    from velune.providers.discovery.nebula import NebulaDiscovery
    models = await NebulaDiscovery().discover()
    assert [m.model_id for m in models] == ["nebula-large"]
```

### Step 8 — Update the documentation

Add `Nebula` to the table in [docs/configuration/providers.md](docs/configuration/providers.md)
and its variable to [docs/configuration/environment-variables.md](docs/configuration/environment-variables.md).
The README graphics state the number of cloud providers, and `tests/test_readme_facts.py`
fails until they match.

---

## How to add a new top-level CLI command

Top-level `velune <command>` entries (as opposed to REPL `/slash` commands,
covered next) are a **declarative spec table**, not eager Typer
registration — this keeps `velune --version` and `velune --help` from
importing every command module's dependency tree on every invocation.

### Step 1 — Add a `CommandSpec`

`velune/cli/registry.py` → `COMMAND_SPECS` tuple

```python
CommandSpec(
    "yourcommand",
    "command",                              # or "typer" for a sub-app group
    "velune.cli.commands.yourcommand",      # module — imported lazily
    "yourcommand_command",                  # attribute to import from it
    _CORE,                                  # panel/group shown in --help
    "One-line description of what it does.",
    bootstrap="full",                       # "light" for read-only/diagnostic commands
),
```

Set `bootstrap="light"` only if the command doesn't touch memory,
retrieval, cognition, or orchestration — that skips the expensive Tier-1
subsystem bootstrap entirely and saves roughly 2 seconds of startup.

### Step 2 — Implement the command function

`velune/cli/commands/yourcommand.py`

The module and function are only imported when this specific command is
invoked, so nothing else needs to change for lazy-import correctness — just
write a normal Typer command function matching the `attr` name from the spec.

### Step 3 — Write a test

`tests/test_cli.py` builds the app with `create_app(register="__all__")` and
drives it with Typer's `CliRunner` — follow the existing `test_doctor_help`-
style tests there to invoke `--help` on your new command and assert it
appears, then add focused tests for its actual logic:

```python
def test_yourcommand_help(app):
    result = runner.invoke(app, ["yourcommand", "--help"])
    assert result.exit_code == 0
```

### Step 4 — Document it

A command that `velune --help` lists needs a page in `docs/terminal-commands/` and a row
in that folder's `overview.md`.

---

## How to add a new slash command

REPL `/slash` commands are registered by a **factory function**, not a
method on the REPL class — this keeps the large `repl.py` focused on
execution logic rather than command-table bookkeeping.

### Step 1 — Register in the slash registry

`velune/cli/slash_dispatcher.py` → `build_slash_registry()`

```python
registry.register(
    SlashCommand(
        name="yourcommand",
        aliases=["yc"],
        description="One-line description of what it does",
        usage="/yourcommand [optional-arg]",
        handler=repl._cmd_yourcommand,
        examples=("/yourcommand", "/yourcommand foo"),
        search_terms=("keyword", "another-keyword"),
    )
)
```

Then add `"yourcommand": "YourCategory"` to the `_BUILTIN_CATEGORIES` dict
at the top of the same file — this is the single source of truth for
`/help` grouping and completion-menu grouping, and a test asserts every
registered built-in has an entry (no silent fallback to "General").

### Step 2 — Implement the handler

Add the async method to `VeluneREPL` (anywhere in the "Command handlers"
section of the class):

```python
async def _cmd_yourcommand(self, args: str) -> None:
    # args is everything after "/yourcommand " — may be empty
    self.console.print(f"[cyan]You typed:[/cyan] {args!r}")
```

Handlers must be `async`. Use `self.console.print()` for all output
(never `print()`). Access the container for services:

```python
model_registry = self.container.get("runtime.model_registry")
```

### Step 3 — Write a test

There's no single `test_repl.py` — REPL handler tests live in files like
`tests/test_repl_prompt_turn.py`. Construct the REPL with
`VeluneREPL.__new__(VeluneREPL)` (bypassing the heavyweight `__init__`) and
set only the attributes your handler touches:

```python
from unittest.mock import MagicMock
from velune.cli.repl import VeluneREPL

def _make_repl() -> VeluneREPL:
    repl = VeluneREPL.__new__(VeluneREPL)
    repl.container = MagicMock()
    repl.console = MagicMock()
    return repl

async def test_cmd_yourcommand():
    repl = _make_repl()
    await repl._cmd_yourcommand("some-arg")
    repl.console.print.assert_called()
```

### Step 4 — Document it

A command that `/help` lists needs a page in `docs/slash-commands/` and a row in that
folder's `overview.md`. `tests/test_slash_commands_doc.py` compares them with the code.

> **Debugging note:** if your handler doesn't seem to fire, check that it's
> actually registered in `build_slash_registry()` — an implemented-but-
> unregistered `_cmd_*` method fails silently (it just never appears in
> `/help` or dispatch), it doesn't raise at import time.

---

## How to add an agent skill or permission profile

`velune run`, `/review` and `/skills use` build a team of agents from two kinds of
Markdown file, so a new kind of task usually needs no Python at all.

- A **skill** (`velune/swarm/skills/<slug>/SKILL.md`) says how a kind of task is done:
  shared knowledge, the default team and its order, which roles may change files, the
  lead, the default permission profile and the kind of output.
- A **permission profile** (`velune/swarm/permissions/<slug>.md`) says what agents may
  do: tool groups (`read`, `search`, `write`, `shell`, `web`, `integrations`), MCP
  servers, `write: none | proposal | workspace`, `commands: none | ask | allowlist`, and
  a tool-call limit.

The frontmatter is flat `key: value` YAML. `velune/swarm/library.py` parses and checks
both, and `/skills view <name>` prints what it loaded. A skill's body is shared by the
whole team, and each `## <role>` section is that role's own instructions:

```markdown
---
name: Documentation
description: Write or update documentation for existing code
triggers: [document, docs, readme, docstring]
team: [reader, writer]
flow: "reader > writer"        # ">" = then, "," = at the same time
lead: writer
writers: [writer]
default_permission: propose-changes
output: diff
max_agents: 3
---
Shared guidance for the whole team.

## reader
Read the code and list what the documentation must cover.

## writer
Write the documentation as proposed edits.
```

`team` is optional: without it, one read-only agent works from the whole body.

Users can add their own in `~/.velune/skills/` (`/skills create` does it for them) and
`~/.velune/permissions/`, and a trusted
repository in `.velune/`. These may add new names but never replace a built-in one, and
the router only picks a project's profile when the user names it with `--permission`.
Whatever a profile says, every write and command still goes through the permission gate,
so a profile can narrow what the user's execution mode allows but never widen it.

Add tests next to `tests/test_swarm_library.py` (parsing) and `tests/test_swarm_run.py`
(a run with `tests/swarm_fakes.py`).

---

## Pull request checklist

Before requesting review:

- [ ] All existing tests pass: `pytest tests/ -q`
- [ ] New code has tests — unit tests for pure logic, integration
      tests for provider/agent/slash-command wiring
- [ ] `ruff check velune/` and `ruff format --check velune/` show zero issues
- [ ] `pyright velune/` shows zero new errors
- [ ] `velune doctor` passes on a clean install (check CI)
- [ ] [CHANGELOG.md](CHANGELOG.md) has an entry under `[Unreleased]`
- [ ] The matching page in `docs/` updated if user-facing behaviour changed
- [ ] No secrets, `.env` files, or API keys committed
- [ ] Branch targets `main` and is rebased to latest `main`

---

## Commit message format

Use [Conventional Commits](https://www.conventionalcommits.org/):

```text
feat: add Nebula provider adapter
fix: handle Ollama connection timeout gracefully
docs: update MCP integration guide
test: add tests for token tracker edge cases
refactor: extract model selector into separate module
chore: raise the httpx floor to 0.28
```

Subject line: imperative tense, ≤ 72 characters, no trailing period.

For breaking changes add `!` after the type: `feat!: remove the /council command`

---

## Code style

- **Python 3.10+** — use `X | Y` not `Optional[X]`, `list[str]` not
  `List[str]` (`requires-python = ">=3.10"`; CI's `test` job runs the full
  matrix down to 3.10, so don't rely on 3.11+-only syntax)
- **async/await throughout** — no blocking I/O inside `async` functions;
  use `asyncio.to_thread()` for CPU-bound work if needed
- **All user-facing output** goes through `self.console.print()` (Rich);
  never `print()`
- **No `shell=True`** in subprocess calls — always pass a list of args
  (CI's `security` job fails the build if it finds one)
- **API keys** always via `velune.providers.keystore.get_key()` / `has_key()`
  — never `os.getenv()` directly in provider code
- **File writes** inside the workspace go through the diff preview
  system — never `path.write_text()` directly in agents or tools
- **No comments** explaining what the code does — use clear names.
  Comment only when explaining a non-obvious invariant or workaround.

---

## Reporting bugs

Open a GitHub issue with:

```text
velune --version
velune doctor
```

Include the exact command that failed, the full error message (run with
`--verbose` for stack traces), and your OS and Python version.

> **Caution:** Do not report security vulnerabilities in public issues.
> Report them via
> [GitHub Security Advisories](https://github.com/Surya-Hariharan/Velune-CLI/security/advisories/new).

---

## Review expectations

- Keep changes focused — one concern per PR.
- Explain the *why* in the PR description; the code explains the *what*.
- Address review comments within a few days; stale PRs may be closed.
- Reviewers run `pytest` locally before approving non-trivial changes.

---

## Licensing of contributions

By submitting a pull request you confirm that:

- you wrote the contribution or otherwise have the right to submit it, and it
  does not include code you are not permitted to license (including code
  copied from incompatible-licensed or proprietary sources);
- your contribution is submitted under, and will be distributed under, the
  project's [Apache License 2.0](LICENSE) (Section 5 of that license);
- you keep whatever rights you hold in your own contribution; and
- contributing does not make you a co-owner of the overall Velune CLI project,
  its name, or its canonical repository. Contributors are credited through the
  Git history and [AUTHORS.md](AUTHORS.md). See also [GOVERNANCE.md](GOVERNANCE.md).

There is no separate CLA.

---

## Code of conduct

This project follows the [Contributor Covenant](CODE_OF_CONDUCT.md).
Violations may be reported to the maintainer.

---

Apache License 2.0 — Copyright 2026 Surya HA
