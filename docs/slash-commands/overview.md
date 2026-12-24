# Slash commands

*Everything you can type at the Velune prompt: 51 commands across 12 categories.*

Type `/` to open the command palette and keep typing to search. Press Tab to complete a command. Each command below has its own page. For commands you run in the terminal, see [Terminal commands](../terminal-commands/overview.md).

## Contents

- [AI](#ai): Run teams of agents, watch background work and tune answers.
- [Execution](#execution): Decide what Velune may do without asking, and stop it.
- [Providers](#providers): Connect the places models come from.
- [Models](#models): Choose, download and remove models.
- [Projects](#projects): Open project folders and index their code.
- [Memory](#memory): Control what the model knows and remembers.
- [Tools](#tools): Add your own behavior.
- [MCP](#mcp): Use tools from MCP servers.
- [Resources](#resources): Work with Docker, databases and HTTP APIs.
- [Git](#git): Look at, undo, review and share changes.
- [Settings](#settings): Change how Velune looks and behaves.
- [System](#system): Manage sessions, get help and recover data.
- [Other things you can type](#other-things-you-can-type)
- [Aliases](#aliases)

## AI

Run teams of agents, watch background work and tune answers.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`dashboard`](dashboard.md) | `dash`, `status` | `/dashboard` | System dashboard: session, state, jobs, alerts, health |
| [`jobs`](jobs.md) | `job` | `/jobs [task\|cognition\|shell] [cancel <id>]` | Show how many background jobs are running, list them, or cancel one |
| [`mode`](mode.md) | None | `/mode [manual\|plan\|auto\|fast\|max\|normal\|status]` | Show or switch modes: manual \| plan \| auto, or fast \| max \| normal |
| [`retry`](retry.md) | None | `/retry [model]` | Regenerate the last response, optionally on a different model |
| [`skills`](skills.md) | `skill` | `/skills [create [path or contents]\|view [name]\|delete [name]\|use <name> <task>]` | List skills and permission profiles, or create, view, delete or use one |

## Execution

Decide what Velune may do without asking, and stop it.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`auto`](auto.md) | None | `/auto` | Auto mode: change the workspace without asking (high-risk still asks) |
| [`manual`](manual.md) | None | `/manual` | Manual mode: read freely, ask before every change |
| [`plan`](plan.md) | None | `/plan [task]` | Plan mode: write a plan to .velune/plans/, change nothing until you approve |
| [`stop`](stop.md) | None | `/stop` | Cancel the foreground task (Ctrl+C) |

## Providers

Connect the places models come from.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`connect`](connect.md) | `login`, `auth` | `/connect [ollama\|lmstudio\|llamacpp\|velune-engine\|openai-compat\|<provider-id>] [path]` | Connect a provider or find local models — cloud keys, Ollama, LM Studio, external drives |
| [`disconnect`](disconnect.md) | None | `/disconnect [ollama\|cloud <provider-id>\|<provider-id>\|mcp <name>\|resource <id>]` | Disconnect a provider, MCP server or resource |

## Models

Choose, download and remove models.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`delete`](delete.md) | None | `/delete <model-id>` | Delete an Ollama model's files from this computer |
| [`model`](model.md) | `m` | `/model [model-id\|use <id>\|list\|status\|remove <id>]` | Switch the active model, or inspect and remove models |
| [`pull`](pull.md) | `download`, `get` | `/pull [model-id]` | Download an Ollama model interactively |

## Projects

Open project folders and index their code.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`index`](index.md) | `cognition`, `cog` | `/index [init\|quick\|standard\|deep\|status\|cancel\|rebuild]` | Index the workspace so Velune understands its code: quick, standard, or deep |
| [`project`](project.md) | `proj`, `workspace` | `/project [open <path>\|close\|status\|list\|add <path>\|<name\|path>]` | Open, close, or inspect project workspaces (no indexing) |

## Memory

Control what the model knows and remembers.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`compact`](compact.md) | None | `/compact [focus]` | Summarize older messages to free context (keeps the latest turns) |
| [`context`](context.md) | `ctx` | `/context` | Show context window usage for the current conversation |
| [`init`](init.md) | None | `/init [--force]` | Create VELUNE.md: project instructions Velune reads every turn |
| [`memory`](memory.md) | `mem` | `/memory [add <text>\|search <words>\|show <id>\|edit <id>\|forget <id>\|auto <on\|off>\|status]` | See, add, edit and delete what Velune remembers |
| [`todos`](todos.md) | `todo` | `/todos` | Show the model's task checklist for the current request |

## Tools

Add your own behavior.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`hooks`](hooks.md) | None | `/hooks` | List active lifecycle hooks and their config |
| [`plugin`](plugin.md) | `plugins`, `pl` | `/plugin [list\|enable <name>\|disable <name>\|reload [name]\|show <name>]` | List, enable, disable, or reload declarative TOML/Markdown plugins |

## MCP

Use tools from MCP servers.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`mcp`](mcp.md) | None | `/mcp [servers\|tools\|resources\|connect <name>\|disconnect <name>\|refresh <name>]` | Inspect MCP servers, tools, and resources — connect external capabilities |

## Resources

Work with Docker, databases and HTTP APIs.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`resource`](resource.md) | `resources`, `res` | `/resource [list\|discover\|configure <id>\|connect <id>\|disconnect <id>\|status\|info <id>]` | Connect and inspect local resources — Docker, PostgreSQL, MySQL, Supabase |

## Git

Look at, undo, review and share changes.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`diff`](diff.md) | `d` | `/diff` | Show the uncommitted changes in the working tree |
| [`issue`](issue.md) | `gh-issue`, `gl-issue` | `/issue <number>` | Fetch a GitHub/GitLab issue and inject it as conversation context |
| [`pr`](pr.md) | `pull-request`, `mr` | `/pr <title> [--base <branch>] [--draft]` | Create a pull request / merge request on GitHub or GitLab |
| [`push`](push.md) | `gp` | `/push [--force]` | Push current branch to remote origin |
| [`review`](review.md) | `code-review` | `/review [--bg] [branch\|A..B\|path] [-- focus]` | Review your changes with the review council (read-only) |
| [`rewind`](rewind.md) | None | `/rewind` | Undo the file changes the agent made in its last turn (skips files changed since) |
| [`sandbox`](sandbox.md) | `sb` | `/sandbox` | Show current sandbox type and status (subprocess or Docker) |

## Settings

Change how Velune looks and behaves.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`config`](config.md) | `cfg` | `/config` | Show current system configuration settings |
| [`crashreports`](crashreports.md) | `crash-reports` | `/crashreports [on\|off]` | Show or toggle opt-in local crash reporting (off by default, never transmitted) |
| [`theme`](theme.md) | `appearance` | `/theme [theme-id\|colorblind\|motion] [on\|off]` | Switch the colour theme, or toggle an accessibility modifier |
| [`vim`](vim.md) | None | `/vim [on\|off\|status]` | Toggle vi key bindings in the prompt |
| [`websearch`](websearch.md) | `web` | `/websearch [on\|off\|status\|duckduckgo\|brave\|searxng]` | Let the model search the web (off by default; asks before each query in MANUAL) |

## System

Manage sessions, get help and recover data.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`backup`](backup.md) | None | `/backup [path] [--include a,b] [--with-secrets]` | Snapshot all Velune state (sessions, config, providers, memory, trust) |
| [`clear`](clear.md) | `cls` | `/clear` | Clear the terminal screen (conversation context is preserved) |
| [`doctor`](doctor.md) | `diag` | `/doctor` | Run environment health checks across all subsystems |
| [`exit`](exit.md) | `quit`, `q` | `/exit` | Exit the Velune session |
| [`fork`](fork.md) | `f` | `/fork [turn]` | Branch into a new session seeded from an earlier turn (original is preserved) |
| [`help`](help.md) | `h`, `?` | `/help [--all] [query]` | Show all available commands, or search them by keyword |
| [`history`](history.md) | `hist` | `/history` | Show REPL command execution history |
| [`new`](new.md) | `fresh` | `/new [title]` | Start a new conversation session (project memory persists) |
| [`recover`](recover.md) | None | `/recover [id] [--all]` | Recover an unsaved session left behind by a crash |
| [`restore`](restore.md) | None | `/restore <archive> [--include a,b] [--overwrite] [--dry-run]` | Restore Velune state from a backup archive |
| [`rig`](rig.md) | `hardware` | `/rig` | Show this computer's CPU, GPU, memory, disks and runtime |
| [`session`](session.md) | `s` | `/session [list\|resume <id>\|summary <id>\|save\|export\|import <path>\|rename <id> <title>\|search <query>]` | Pick, resume, save, export, import, rename, or search sessions (no args = interactive picker) |
| [`stats`](stats.md) | `usage` | `/stats` | Show this conversation's tokens, cost, context, requests and tools |
| [`trace`](trace.md) | `logs` | `/trace [limit] [type-filter]` | Show recent execution trace events for this workspace |

## Other things you can type

| Type | Result |
| --- | --- |
| `@path/to/file` | Adds a file to your prompt |
| `!<command>` | Runs a command in the project, such as `!git status`. It passes the same permission checks as the model's commands, without a shell, so pipes and `cd` do not work. The model sees the output with your next message |
| `# <note>` | Adds a note to `VELUNE.md`. See [/init](init.md) |

You can add commands of your own. See [Custom commands](../extending/custom-commands.md).

## Aliases

| Alias | Command |
| --- | --- |
| `/?` | [/help](help.md) |
| `/appearance` | [/theme](theme.md) |
| `/auth` | [/connect](connect.md) |
| `/cfg` | [/config](config.md) |
| `/cls` | [/clear](clear.md) |
| `/code-review` | [/review](review.md) |
| `/cog` | [/index](index.md) |
| `/cognition` | [/index](index.md) |
| `/crash-reports` | [/crashreports](crashreports.md) |
| `/ctx` | [/context](context.md) |
| `/d` | [/diff](diff.md) |
| `/dash` | [/dashboard](dashboard.md) |
| `/diag` | [/doctor](doctor.md) |
| `/download` | [/pull](pull.md) |
| `/f` | [/fork](fork.md) |
| `/fresh` | [/new](new.md) |
| `/get` | [/pull](pull.md) |
| `/gh-issue` | [/issue](issue.md) |
| `/gl-issue` | [/issue](issue.md) |
| `/gp` | [/push](push.md) |
| `/h` | [/help](help.md) |
| `/hardware` | [/rig](rig.md) |
| `/hist` | [/history](history.md) |
| `/job` | [/jobs](jobs.md) |
| `/login` | [/connect](connect.md) |
| `/logs` | [/trace](trace.md) |
| `/m` | [/model](model.md) |
| `/mem` | [/memory](memory.md) |
| `/mr` | [/pr](pr.md) |
| `/pl` | [/plugin](plugin.md) |
| `/plugins` | [/plugin](plugin.md) |
| `/proj` | [/project](project.md) |
| `/pull-request` | [/pr](pr.md) |
| `/q` | [/exit](exit.md) |
| `/quit` | [/exit](exit.md) |
| `/res` | [/resource](resource.md) |
| `/resources` | [/resource](resource.md) |
| `/s` | [/session](session.md) |
| `/sb` | [/sandbox](sandbox.md) |
| `/skill` | [/skills](skills.md) |
| `/status` | [/dashboard](dashboard.md) |
| `/todo` | [/todos](todos.md) |
| `/usage` | [/stats](stats.md) |
| `/web` | [/websearch](websearch.md) |
| `/workspace` | [/project](project.md) |
