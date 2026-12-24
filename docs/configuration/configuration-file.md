# Configuration file

*Change how Velune behaves with `velune.toml`.*

## Where it is

Velune uses the first `velune.toml` it finds:

1. In the project folder.
2. In a folder above it.
3. In `~/.velune/`.

`velune config show` tells you which file is in use.

## How to change a setting

```bash
velune config set execution.mode plan
velune config get execution.mode
```

Or edit the file. [`velune.example.toml`](velune.example.toml) has the common settings with an explanation of each.

A value in the file wins over an environment variable, and both win over the defaults. Never put API keys in this file.

## Settings

### `[execution]`: what Velune may do

| Setting | Default | Meaning |
| --- | --- | --- |
| `mode` | `"manual"` | The mode a session starts in: `manual`, `plan` or `auto` |
| `native_tools` | `true` | Let the model use tools in chat |
| `max_tool_turns` | `10` | How many rounds of tool use one answer may take (1 to 50) |
| `allowed_executables` | A list | Programs the model may start |
| `council_auto_commit` | `false` | Commit the changes a team makes |
| `docker_sandbox` | `false` | Run commands inside a Docker container |
| `docker_image` | `"python:3.12-slim"` | The image for that container |

### `[providers]`: models

| Setting | Default | Meaning |
| --- | --- | --- |
| `default_provider` | `"openai"` | The provider used when you have not chosen a model |
| `cost_threshold_usd` | `0.01` | Ask before a cloud call that may cost more than this. `0` always asks |
| `max_concurrent_requests` | `4` | Requests to one provider at the same time |
| `moe_engine` | `true` | Run Ollama's mixture-of-experts models on the Velune engine, if it is installed |

`[providers.<id>]` accepts `base_url`, the provider's address.

### `[workspace]`: indexing

| Setting | Default | Meaning |
| --- | --- | --- |
| `index_on_init` | `true` | Index a project when it opens |
| `watch_files` | `true` | Notice changed files in the background |
| `git_aware` | `true` | Follow git changes too |

### `[context]`, `[memory]` and `[retrieval]`

| Setting | Default | Meaning |
| --- | --- | --- |
| `context.max_tokens` | `128000` | The most tokens to use as context |
| `memory.auto_save` | `true` | Let the model save short facts |
| `retrieval.vector_weight` | `0.5` | How much meaning counts in code search. No effect yet |
| `retrieval.lexical_weight` | `0.3` | How much matching words count |
| `retrieval.graph_weight` | `0.2` | How much connections between files count. No effect yet |
| `retrieval.rerank_top_k` | `10` | How many results to keep |

### `[swarm]`: agent teams

| Setting | Default | Meaning |
| --- | --- | --- |
| `max_seconds` | `600` | Longest time for one run |
| `max_calls` | `40` | Most model calls |
| `max_tokens` | `200000` | Most tokens |
| `turns_per_agent` | `8` | Rounds of tool use per agent |
| `parallel_cloud` | `3` | Agents at once on a cloud provider |
| `parallel_local` | `1` | Agents at once on a local server |

`[swarm.models]` gives a role its own model, for example `reviewer = "anthropic/<model-id>"`.

### `[display]` and `[theme]`

| Setting | Default | Meaning |
| --- | --- | --- |
| `theme.active` | `"velune"` | The color theme |
| `display.colorblind_mode` | `false` | Colors that are easier to tell apart |
| `display.reduced_motion` | `false` | No animations |
| `display.vim_mode` | `false` | Vi keys for typing |
| `display.math_rendering` | `true` | Show formulas nicely |
| `display.composer_min_lines` | `3` | Smallest height of the input box |
| `display.composer_max_lines` | `8` | Largest height of the input box |

### `[update]`, `[web]` and `[telemetry]`

| Setting | Default | Meaning |
| --- | --- | --- |
| `update.auto` | `"ask"` | `ask`, `notify` or `off` |
| `update.check_interval_hours` | `24` | Hours between checks |
| `web.search` | `"off"` | `off`, `duckduckgo`, `brave` (needs `BRAVE_API_KEY`) or `searxng` |
| `web.searxng_url` | None | The address of your SearXNG server |
| `telemetry.enabled` | `true` | Count tokens, cost and speed, on this computer only |
| `telemetry.crash_reports_enabled` | `false` | Save a crash report on this computer |

### Connections

| Section | See |
| --- | --- |
| `[mcp]` | [MCP servers](../integrations/mcp.md) |
| `[resources.docker]` | [Docker](../integrations/docker.md) |
| `[resources.postgres]`, `[resources.mysql]`, `[resources.supabase]` | [Databases](../integrations/databases.md) |
| `[resources.http]` | [HTTP APIs](../integrations/http.md) |
| `[hooks]` | [Hooks](../extending/hooks.md) |

## Project files and trust

A project can bring its own `velune.toml`. Until you trust the folder with `velune trust add`, Velune ignores its provider addresses, MCP servers and hooks, and every setting that would make Velune less careful, such as Auto mode or more allowed programs. The same goes for a `.env` file in the project. Velune tells you which settings it ignored.

Harmless settings such as the theme still work, and so do stricter ones.

## Related

[velune config](../terminal-commands/config.md) · [/config](../slash-commands/config.md) · [Environment variables](environment-variables.md)
