# Developing Velune

*Set up, test and change the code.*

[CONTRIBUTING.md](../../CONTRIBUTING.md) explains how to open a pull request. This page explains how the code fits together.

## Set up

```bash
git clone https://github.com/Surya-Hariharan/Velune-CLI
cd Velune-CLI
python -m venv .venv
```

Activate the environment (`source .venv/bin/activate`, or `.venv\Scripts\activate` on Windows), then:

```bash
pip install -e ".[all,dev]"
velune doctor
```

On Windows, always work with the environment active. Otherwise tests that start programs fail with "resolved to untrusted path".

## Check your change

```bash
pytest                          # all tests
pytest -k provider -q           # some of them
ruff check velune/
ruff format --check velune/
pyright velune/
```

All of these must pass. They run for every pull request on Windows, macOS and Linux, with Python 3.10 to 3.14.

If you change the engine, run these in the `engine` folder too:

```bash
cargo fmt --all -- --check
cargo clippy --locked --workspace --all-targets --release -- -D warnings
cargo test --locked --workspace --release -- --test-threads=1
```

## How the code is arranged

Parts higher in this list may use parts below them:

```text
cli                              commands, screen, rendering
swarm, orchestration             agent teams, the tool loop
cognition, context, retrieval    prompts, context, search
memory, intelligence             memories, change detection
repository, knowledge            code index, code graph
tools, execution, permissions    actions and their checks
resources, mcp, hooks, plugins   integrations and extensions
providers, models                model services
kernel, core                     settings, start-up, shared helpers
```

The `engine` folder is a separate Rust program. Velune starts it and talks to it through pipes.

## How it starts

1. `velune/main.py` starts the command line. It loads only the command you typed.
2. The runtime is built in two steps. Step 0 is quick: settings, providers and models. Step 1 loads in the background: index, memory, search and tools.
3. Each part is created by a function in its package's `subsystems.py`, and found through the container it is given. Do not use the global `get_container()`: it is a different one, and it is empty.

## Where to add things

| To add | Look at |
| --- | --- |
| A provider or slash command | [CONTRIBUTING.md](../../CONTRIBUTING.md) |
| A tool for the model | `velune/tools/base/tool.py`, then register it in `velune/tools/subsystems.py` |
| An integration | `velune/resources/base.py`: one class that lists its actions |
| A skill or permission profile | `velune/swarm/skills` and `velune/swarm/permissions` |
| A model type for the local engine | `engine/README.md` |
| A setting | `velune/kernel/config.py`, and [Configuration file](../configuration/configuration-file.md) |

## Rules to keep

- Every action goes through the permission check. A tool describes what it will do with `describe_actions`, and never changes files on its own path.
- Never use `shell=True`.
- Print through the session's console. `print` breaks the full screen view.
- Keep slow work off the start and off the screen's thread.
- Secrets never appear in messages, logs or results.
- The package must install without a compiler.

## Tests

- Test through the real path: the registry, the permission check and the tool loop, with a scripted model. A command that nobody registered has been a common bug.
- Use real files and a real SQLite database in a temporary folder instead of stand-ins.
- No test needs a network, Docker, a database or an API key. Optional live tests are turned on with variables such as `VELUNE_LIVE_TESTS=1`.

## Documentation

- Every command that `/help` or `velune --help` lists has a page in `docs/slash-commands` or `docs/terminal-commands`. Older names appear only in the overview of their folder. Tests compare the slash commands with the code.
- Say each thing in one place and link to it.
- Pages always go in a folder, and each folder has an `overview.md`.
- Tests also check links, the settings on the HTTP page, and the tables of platforms, exit codes and data categories.

## Related

[How Velune works](how-it-works.md) · [SECURITY.md](../../SECURITY.md)
