# Slash commands

*35 commands across 12 categories. Use `/help --all` to include advanced and compatibility commands.*

Type `/` to open the command palette and keep typing to search. Press Tab to complete a command. Each command in the tables below has its own page. For commands you run in the terminal, see [Terminal commands](../terminal-commands/overview.md).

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
- [Advanced and compatibility commands](#advanced-and-compatibility-commands)
- [Aliases](#aliases)

## AI

Run teams of agents, watch background work and tune answers.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`agents`](agents.md) | None | `/agents [skill]` | Inspect agent teams and their execution order |
| [`effort`](effort.md) | None | `/effort [fast\|normal\|max\|status]` | Choose speed and context depth without changing permissions |
| [`skills`](skills.md) | `skill` | `/skills [create [path or contents]\|view [name]\|delete [name]\|use <name> <task>\|git <push\|pr\|issue>]` | List skills and permission profiles, or create, view, delete or use one |
| [`status`](status.md) | `dashboard`, `dash` | `/status` | System dashboard: session, state, jobs, alerts, health |
| [`tasks`](tasks.md) | `jobs`, `job` | `/tasks [task\|cognition\|shell\|todos\|cancel <id>]` | List or cancel background jobs and view the task checklist |

## Execution

Decide what Velune may do without asking, and stop it.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`permissions`](permissions.md) | None | `/permissions [manual\|plan\|auto\|sandbox\|status]` | View permissions, change execution mode or inspect the sandbox |
| [`plan`](plan.md) | None | `/plan [task \| --status \| --resume [name]]` | Plan mode: write a plan to .velune/plans/, change nothing until you approve |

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
| [`model`](model.md) | `m` | `/model [model-id\|use <id>\|list\|status\|remove <id>\|pull <id>\|delete <id>]` | Select, download or remove models |

## Projects

Open project folders and index their code.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`project`](project.md) | `proj`, `workspace` | `/project [open <path>\|close\|status\|list\|add <path>\|index [profile]\|<name\|path>]` | Open, inspect or index project workspaces |

## Memory

Control what the model knows and remembers.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`compact`](compact.md) | None | `/compact [focus]` | Summarize older messages to free context (keeps the latest turns) |
| [`context`](context.md) | `ctx` | `/context` | Show context window usage for the current conversation |
| [`init`](init.md) | None | `/init [--force]` | Create VELUNE.md: project instructions Velune reads every turn |
| [`memory`](memory.md) | `mem` | `/memory [add <text>\|search <words>\|show <id>\|edit <id>\|forget <id>\|auto <on\|off>\|status]` | See, add, edit and delete what Velune remembers |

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
| [`mcp`](mcp.md) | None | `/mcp [catalog\|search\|add\|login\|list\|tools\|resources\|test\|doctor\|enable\|disable\|restrict\|remove\|servers\|connect\|disconnect\|refresh] [name]` | Inspect MCP servers, tools, and resources — connect external capabilities |

## Resources

Work with Docker, databases and HTTP APIs.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`resource`](resource.md) | `resources`, `res` | `/resource [list\|discover\|configure <id> [name]\|connect <id> [name]\|disconnect <id>\|status\|info <id>]` | Connect and inspect Docker, PostgreSQL, MySQL, MariaDB, Supabase and Postman |

## Git

Look at, undo, review and share changes.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`diff`](diff.md) | `d` | `/diff` | Show the uncommitted changes in the working tree |
| [`review`](review.md) | `code-review` | `/review [--bg] [branch\|A..B\|path] [-- focus]` | Review your changes with the review council (read-only) |
| [`rewind`](rewind.md) | None | `/rewind` | Undo the file changes the agent made in its last turn (skips files changed since) |

## Settings

Change how Velune looks and behaves.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`config`](config.md) | `cfg` | `/config [vim\|websearch\|crashreports] [value]` | Show settings or configure Vim, web search and crash reports |
| [`theme`](theme.md) | `appearance` | `/theme [theme-id\|colorblind\|motion] [on\|off]` | Switch the colour theme, or toggle an accessibility modifier |

## System

Manage sessions, get help and recover data.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| [`clear`](clear.md) | `cls` | `/clear` | Clear the terminal screen (conversation context is preserved) |
| [`copy`](copy.md) | None | `/copy [code]` | Copy the last response or its last code block |
| [`doctor`](doctor.md) | `diag` | `/doctor [hardware\|trace [limit] [type-filter]]` | Run environment health checks across all subsystems |
| [`exit`](exit.md) | `quit`, `q` | `/exit` | Exit the Velune session |
| [`export`](export.md) | None | `/export [id]` | Export the current or a saved session to Markdown |
| [`fork`](fork.md) | `f` | `/fork [turn]` | Branch into a new session seeded from an earlier turn (original is preserved) |
| [`help`](help.md) | `h`, `?` | `/help [--all] [query]` | Show all available commands, or search them by keyword |
| [`new`](new.md) | `fresh` | `/new [title]` | Start a new conversation session (project memory persists) |
| [`rename`](rename.md) | None | `/rename <title>` | Rename the current conversation |
| [`resume`](resume.md) | None | `/resume [id]` | Pick a saved session or resume one by ID |
| [`usage`](usage.md) | `stats` | `/usage` | Show this conversation's tokens, cost, context, requests and tools |

## Other things you can type

| Type | Result |
| --- | --- |
| `@path/to/file` | Adds a file to your prompt |
| `!<command>` | Runs a command in the project, such as `!git status`. It passes the same permission checks as the model's commands, without a shell, so pipes and `cd` do not work. The model sees the output with your next message |
| `# <note>` | Adds a note to `VELUNE.md`. See [/init](init.md) |

You can add commands of your own. See [Custom commands](../extending/custom-commands.md).

## Advanced and compatibility commands

These still work when typed directly. `/help --all` lists them. Two have no replacement:

| Type | Result |
| --- | --- |
| `/retry [model]` | Asks the last question again, on another model if you name one. Your active model stays the same, and so do files the first answer changed |
| `/history` | Shows the last 25 things you typed |

The others are older names. Use the ones on the right:

| Earlier spelling | Use instead |
| --- | --- |
| `/auto`, `/manual` | [`/permissions auto`, `/permissions manual`](permissions.md) |
| `/backup`, `/restore` | [`velune backup`](../terminal-commands/backup.md) and [`velune restore`](../terminal-commands/restore.md) in the terminal |
| `/crashreports`, `/vim`, `/websearch` | [`/config crashreports`, `/config vim`, `/config websearch`](config.md) |
| `/dashboard` | [`/status`](status.md) |
| `/delete`, `/pull` | [`/model delete`, `/model pull`](model.md) |
| `/index` | [`/project index`](project.md) |
| `/issue`, `/pr`, `/push` | [`/skills git issue`, `/skills git pr`, `/skills git push`](skills.md) |
| `/jobs` | [`/tasks`](tasks.md) |
| `/mode` | [`/permissions`](permissions.md) or [`/effort`](effort.md) |
| `/recover` | [`velune recover`](../terminal-commands/recover.md) in the terminal |
| `/rig`, `/trace` | [`/doctor hardware`, `/doctor trace`](doctor.md) |
| `/sandbox` | [`/permissions sandbox`](permissions.md) |
| `/session` | [`/resume`](resume.md), which also lists its other options |
| `/stats` | [`/usage`](usage.md) |
| `/stop` | Ctrl+C during a task. Files already changed stay changed. Undo them with [`/rewind`](rewind.md) |
| `/todos` | [`/tasks todos`](tasks.md) |

## Aliases

| Alias | Command |
| --- | --- |
| `/?` | [/help](help.md) |
| `/appearance` | [/theme](theme.md) |
| `/auth` | [/connect](connect.md) |
| `/cfg` | [/config](config.md) |
| `/cls` | [/clear](clear.md) |
| `/code-review` | [/review](review.md) |
| `/cog` | [/project index](project.md) |
| `/cognition` | [/project index](project.md) |
| `/crash-reports` | [/config crashreports](config.md) |
| `/ctx` | [/context](context.md) |
| `/d` | [/diff](diff.md) |
| `/dash` | [/status](status.md) |
| `/diag` | [/doctor](doctor.md) |
| `/download` | [/model pull](model.md) |
| `/f` | [/fork](fork.md) |
| `/fresh` | [/new](new.md) |
| `/get` | [/model pull](model.md) |
| `/gh-issue` | [/skills git issue](skills.md) |
| `/gl-issue` | [/skills git issue](skills.md) |
| `/gp` | [/skills git push](skills.md) |
| `/h` | [/help](help.md) |
| `/hardware` | [/doctor hardware](doctor.md) |
| `/hist` | `/history` |
| `/job` | [/tasks](tasks.md) |
| `/login` | [/connect](connect.md) |
| `/logs` | [/doctor trace](doctor.md) |
| `/m` | [/model](model.md) |
| `/mem` | [/memory](memory.md) |
| `/mr` | [/skills git pr](skills.md) |
| `/pl` | [/plugin](plugin.md) |
| `/plugins` | [/plugin](plugin.md) |
| `/proj` | [/project](project.md) |
| `/pull-request` | [/skills git pr](skills.md) |
| `/q` | [/exit](exit.md) |
| `/quit` | [/exit](exit.md) |
| `/res` | [/resource](resource.md) |
| `/resources` | [/resource](resource.md) |
| `/s` | [/resume](resume.md) |
| `/sb` | [/permissions sandbox](permissions.md) |
| `/skill` | [/skills](skills.md) |
| `/todo` | [/tasks todos](tasks.md) |
| `/web` | [/config websearch](config.md) |
| `/workspace` | [/project](project.md) |
