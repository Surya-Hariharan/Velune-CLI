# Slash Commands

*The full reference for everything you can type inside the Velune CLI REPL —
51 commands across 12 categories.*

For commands run in the terminal *before* the REPL starts (`velune run`,
`velune doctor`, …), see the [command table in the reference](reference.md#commands)
or run `velune --help`.

---

## Contents

- [AI](#ai)
- [Execution](#execution)
- [Providers](#providers)
- [Models](#models)
- [Projects](#projects)
- [Memory](#memory)
- [Tools](#tools)
- [MCP](#mcp)
- [Resources](#resources)
- [Git](#git)
- [Settings](#settings)
- [System](#system)
- [Alias quick lookup](#alias-quick-lookup)
- [Adding your own commands](#adding-your-own-commands)

---

Every command below is registered in
[`velune/cli/slash_dispatcher.py`](../velune/cli/slash_dispatcher.py) via
`build_slash_registry()`, and grouped into categories by the canonical
`_BUILTIN_CATEGORIES` table in that same file. Type `/help` inside the REPL
for the live, always-current list — this doc can drift; `/help` cannot.
Tab-completion works for every command and, after `/model `, for model IDs
too.

> Commands loaded from workspace TOML files or declarative plugins register
> into this same table at startup, so they get tab-completion, palette
> search, and `/help` listing for free — see
> [Adding your own commands](#adding-your-own-commands).

---

## AI

Running tasks through the council, and controlling how much of
it runs.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `skills` | `skill` | `/skills [create [path or contents]\|view [name]\|delete [name]\|use <name> <task>]` | List skills and permission profiles, or create, view, delete or use one |
| `jobs` | `job` | `/jobs [task\|cognition\|shell] [cancel <id>]` | Show how many background jobs are running, list them, or cancel one |
| `dashboard` | `dash`, `status` | `/dashboard` | System dashboard: session, state, jobs, alerts, health |
| `mode` | *(none)* | `/mode [manual\|plan\|auto\|fast\|max\|normal\|status]` | Show or switch modes: manual \| plan \| auto, or fast \| max \| normal |
| `retry` | *(none)* | `/retry [model]` | Regenerate the last response, optionally on a different model |

> `/review` runs a team of agents over your changes,
> and `/skills use <name> <task>` runs one on any other task. `/skills create` takes pasted
> contents or a path to a `.md` file or skill folder, and saves it in `~/.velune/skills/`.
> `/skills delete` removes only skills in that folder, after asking. One
> `/rewind` undoes everything a run changed.
> `/mode fast`, `/mode max` and `/mode normal` set the model, context budget
> and retrieval depth for the session. `/mode manual`, `/mode plan` and `/mode auto`
> do the same as the commands in the next section, and `/mode` shows both kinds.

---

## Execution

Who may change what. The execution mode decides whether Velune asks before
changing your workspace; it is separate from the fast / normal / max modes
above, which choose how hard the model thinks. Press **Shift+Tab** to cycle
MANUAL → PLAN → AUTO; the status bar starts with the current mode (● MANUAL, ⏸ PLAN,
⏵⏵ AUTO) and briefly confirms each switch. While a plan is pending the badge says so,
e.g. `⏸ PLAN · awaiting approval`.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `manual` | *(none)* | `/manual` | Manual mode: read freely, ask before every change |
| `plan` | *(none)* | `/plan [task]` | Plan mode: write a plan to .velune/plans/, change nothing until you approve |
| `auto` | *(none)* | `/auto` | Auto mode: change the workspace without asking (high-risk still asks) |
| `stop` | *(none)* | `/stop` | Cancel the foreground task (Ctrl+C) |

> **MANUAL** (default) — Velune reads, searches and analyzes freely, and
> shows you every change (files, folders, state-changing commands) for
> approval first. Related changes are previewed together.
>
> The model can also save a short memory in any mode, PLAN included: that changes Velune's own store, never
> your project. `/memory auto off` turns it off.
>
> **PLAN** — Velune investigates and writes a plan to
> `.velune/plans/<name>.md` (objective, findings, proposed changes, files
> affected, risks, rollback, execution order), then asks what to do with it:
> keep it for later, approve and run it, revise it or discard it. Ask for changes as often as you like — the plan is revised,
> nothing runs. Reply with an explicit approval (*approve*, *yes*, *go ahead*,
> *implement it*) to execute it; anything outside the plan's file list asks
> again. Approval only counts in PLAN mode, and only for the plan it was given
> to: leaving PLAN mode, Ctrl+C, an error or a turn that changes nothing pauses a
> running plan (it needs a fresh approval to continue), and a plan that is still waiting stays unapproved however you
> switch modes.
>
> **AUTO** — Velune creates, edits and deletes files and runs commands inside
> the workspace without asking, iterating until the task is done. It never
> changes anything outside the workspace — switch to MANUAL to allow a
> location. Locations you allowed earlier in MANUAL do not carry into AUTO.
>
> **Still confirmed in every mode:** high-risk operations (`git reset --hard`,
> `git clean`, force-push, recursive deletes, system or global installs,
> environment/registry/firewall changes) and reading or changing secrets
> (`.env`, keys, `~/.ssh`). In MANUAL and PLAN, anything outside the
> workspace also asks (allow once / for this task / deny); in AUTO reading
> outside it asks and changing it is refused. A command that names a path
> outside the workspace (`../x`, an absolute path) counts as outside.
> Commands such as `sudo` or disk formatting are never run. These rules are
> enforced in code at the tool layer, not by instructions to the model. Start
> in a mode with `velune --mode manual|plan|auto` or set `[execution] mode`
> in `velune.toml`.

---

## Providers

Connecting and managing cloud/local AI providers.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `connect` | `login`, `auth` | `/connect [ollama\|lmstudio\|llamacpp\|velune-engine\|openai-compat\|<provider-id>] [path]` | Connect a provider or find local models — cloud keys, Ollama, LM Studio, external drives |
| `disconnect` | *(none)* | `/disconnect [ollama\|cloud <provider-id>\|<provider-id>\|mcp <name>\|resource <id>]` | Disconnect a provider, MCP server or resource |

> **Subcommands are visible in the palette.** Type `/` and every command shows
> `▸N` when it has subcommands; type a command and a space (`/connect `) to list
> them, or search by what you want (`/ollama`, `/drive`, `/gguf`, `/resume`) to
> jump straight to the row, e.g. `/connect ollama`. Enter runs a subcommand, or
> fills in `/model use ` when it needs an argument.
>
> `/disconnect ollama` or `/disconnect cloud openai` disables that provider until
> you reconnect with `/connect`. Stored keys and files are preserved. Keys are AES-GCM
> encrypted at rest, with the master key held in your OS keyring. `/login`
> still works as an alias, but `/connect` is the name that actually describes
> what it does — this isn't a username/password sign-in.
>
> Managing saved providers (status, test, edit, remove) is done in the terminal with
> `velune provider ...`.

---

## Models

Switching and managing models (finding and connecting them is `/connect`). Benchmarks run from the terminal:
`velune models benchmark`.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `model` | `m` | `/model [model-id\|use <id>\|list\|status\|remove <id>]` | Switch the active model, or inspect and remove models |
| `pull` | `download`, `get` | `/pull [model-id]` | Download an Ollama model interactively |
| `delete` | *(none)* | `/delete <model-id>` | Delete an Ollama model's files from this computer |

---

## Projects

Opening workspaces and indexing them so Velune CLI understands the code.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `project` | `proj`, `workspace` | `/project [open <path>\|close\|status\|list\|add <path>\|<name\|path>]` | Open, close, or inspect project workspaces (no indexing) |
| `index` | `cognition`, `cog` | `/index [init\|quick\|standard\|deep\|status\|cancel\|rebuild]` | Index the workspace so Velune understands its code: quick, standard, or deep |

> Opening the REPL in a recognised project starts a background index (turn it
> off with `[workspace] index_on_init = false`), and a stale index is refreshed
> in the background. Bare `/index` behaves like `/index init` (a
> standard-depth scan with an intro banner). `/index rebuild` runs the
> same full reindex as `/index deep` — there's no separate "wipe and
> start clean" mode, since a deep pass already rebuilds from scratch.
> A `/index` run you start previews the file count and asks you to confirm
> before indexing. `/cognition` is kept as a full alias of `/index` for anyone
> used to the old name.

---

## Memory

What Velune remembers between sessions, and the context window.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `memory` | `mem` | `/memory [add <text>\|search <words>\|show <id>\|edit <id>\|forget <id>\|auto <on\|off>\|status]` | See, add, edit and delete what Velune remembers |
| `context` | `ctx` | `/context` | Show context window usage for the current conversation |
| `todos` | `todo` | `/todos` | Show the model's task checklist for the current request |
| `compact` | — | `/compact [focus]` | Summarize older messages to free context (keeps the latest turns) |
| `init` | — | `/init [--force]` | Create VELUNE.md: project instructions Velune reads every turn |

> **Shell passthrough.** Type `!<command>` (for example `!git status` or `!pytest -q`) to run a
> command in the workspace without asking the model. It goes through the same permission checks
> as the model's `execute_command` tool, runs without a shell (no pipes or `cd`), and its output
> is shared with the model on your next message.

> **Project instructions.** Velune reads `VELUNE.md`, `AGENTS.md` and `CLAUDE.md` from the
> project root (and `~/.velune/VELUNE.md` for every project) at the start of every turn.
> `/init` drafts a `VELUNE.md`; type `# <note>` at the prompt to append a note to it.

> **Memories.** `/memory` opens a browser of everything saved; Enter on a row edits, pins,
> moves or forgets it.
>
> | You type | What happens |
> | --- | --- |
> | `/memory add <text>` | Saved for this project and recalled when a prompt is about it |
> | `/memory add --user <text>` | Saved for every project |
> | `/memory add --pin <text>` | Sent with every message (up to about 600 tokens in total) |
> | `/memory edit <id> --kind decision` | Also `--pin`, `--unpin`, `--user`, `--project`, or new text |
> | `/memory forget <id>` | Deleted for good, after a confirmation |
> | `/memory forget session [id]` | Deletes a session's recorded turns (this session without an id) |
> | `/memory forget history --older-than 90` | Deletes recorded turns older than 90 days |
> | `/memory forget auto` | Deletes everything the model saved by itself in this project |
>
> Kinds are `fact` (the default), `preference`, `convention` and `decision`. The start of an id is enough.
> Text that looks like it holds a password or API key is refused.
>
> **Automatic saving.** The chat model may save short facts about the project by itself, up to 3 per
> turn and 200 per project. Each save is shown with the command that removes it.
> `/memory auto off` turns this off. These memories are never pinned, never reach other projects, and
> are given to the model as data rather than as instructions.
>
> **Local stays local.** While a cloud model is active, Velune does not recall turns you had with a
> local model. Saved memories are sent to whichever model you use.
>
> Memories are private to this computer. For instructions to share with your team, use `VELUNE.md`.
> `/memory clear` is gone: use `/new`, or `/memory forget session`.

---

## Tools

Lifecycle hooks and the plugin system.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `hooks` | *(none)* | `/hooks` | List active lifecycle hooks and their config |
| `plugin` | `plugins`, `pl` | `/plugin [list\|enable <name>\|disable <name>\|reload [name]\|show <name>]` | List, enable, disable, or reload declarative TOML/Markdown plugins |

---

## MCP

Inspecting and connecting Model Context Protocol servers.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `mcp` | *(none)* | `/mcp [servers\|tools\|resources\|connect <name>\|disconnect <name>\|refresh <name>]` | Inspect MCP servers, tools, and resources — connect external capabilities |

> `/mcp` has no `add` subcommand — new servers are declared in `.mcp.json`
> (or `velune.toml [mcp.servers]`) and picked up by `/mcp connect` or the
> periodic file-watch hot-reload. See [mcp.md](mcp.md).

---

## Resources

Connecting to local infrastructure — Docker, databases — as approval-gated
resources.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `resource` | `resources`, `res` | `/resource [list\|discover\|configure <id>\|connect <id>\|disconnect <id>\|status\|info <id>]` | Connect and inspect local resources — Docker, PostgreSQL, MySQL, Supabase |

> `/resource configure <id>` interactively collects and encrypts
> credentials for a database connector (aliases: `set`, `config`). Resource
> actions are decided by the same permission gate as the agent's own tools, so
> they follow your execution mode: reads always run, Manual asks before any
> change, Plan refuses changes, and Auto runs ordinary changes but still asks
> for destructive ones and for anything this task did not create (for example a
> container that was already running). `/resource info <id>` lists each action
> with its permission scope, such as `docker.container.stop`.

---

## Git

Git and forge (GitHub/GitLab) integration, plus the execution sandbox.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `diff` | `d` | `/diff` | Show the uncommitted changes in the working tree |
| `review` | `code-review` | `/review [--bg] [branch\|A..B\|path] [-- focus]` | Review your changes with the review council (read-only) |
| `rewind` | *(none)* | `/rewind` | Undo the file changes the agent made in its last turn (skips files changed since) |
| `push` | `gp` | `/push [--force]` | Push current branch to remote origin |
| `pr` | `pull-request`, `mr` | `/pr <title> [--base <branch>] [--draft]` | Create a pull request / merge request on GitHub or GitLab |
| `issue` | `gh-issue`, `gl-issue` | `/issue <number>` | Fetch a GitHub/GitLab issue and inject it as conversation context |
| `sandbox` | `sb` | `/sandbox` | Show current sandbox type and status (subprocess or Docker) |

---

## Settings

Configuration and appearance.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `config` | `cfg` | `/config` | Show current system configuration settings |
| `theme` | `appearance` | `/theme [theme-id\|colorblind\|motion] [on\|off]` | Switch the colour theme, or toggle an accessibility modifier |
| `vim` | — | `/vim [on\|off\|status]` | Toggle vi key bindings in the prompt |
| `websearch` | `web` | `/websearch [on\|off\|status\|duckduckgo\|brave\|searxng]` | Let the model search the web (off by default; asks before each query in MANUAL) |
| `crashreports` | `crash-reports` | `/crashreports [on\|off]` | Show or toggle opt-in local crash reporting (off by default, never transmitted) |

> Typing `/theme` and pressing Enter opens the **theme palette** — arrow keys
> to browse, Enter to apply. The change is immediate and applies to every
> surface (transcript, prompt, palettes, status bar, panels); nothing needs
> restarting. The choice is saved to `[theme] active` in `velune.toml`.
>
> Themes: `velune` (default), `amber`, `emerald`, `crimson`, `azure`, `graphite`, `abyss`,
> `verdigris`, `orchid`, `solstice`, `glacier`, `ember`, `mulberry`, `lichen` and `nocturne`.
> `/theme emerald` applies one directly without opening the palette. Terminals that set
> `COLORTERM=truecolor` show the exact colours; others show the nearest of 256.
>
> **Themes and accessibility settings are separate.** A theme is a colour
> palette; `colorblind` (Okabe-Ito severity colours) and `motion` (static
> spinners) are independent modifiers that layer on top and survive a theme
> change. `/theme colorblind on` and `/theme motion off` still work exactly
> as before.
>

---

## System

Session lifecycle, diagnostics, and disaster recovery.

| Command | Aliases | Usage | Description |
| --- | --- | --- | --- |
| `help` | `h`, `?` | `/help [--all] [query]` | Show all available commands, or search them by keyword |
| `exit` | `quit`, `q` | `/exit` | Exit the Velune session |
| `clear` | `cls` | `/clear` | Clear the terminal screen (conversation context is preserved) |
| `new` | `fresh` | `/new [title]` | Start a new conversation session (project memory persists) |
| `fork` | `f` | `/fork [turn]` | Branch into a new session seeded from an earlier turn (original is preserved) |
| `doctor` | `diag` | `/doctor` | Run environment health checks across all subsystems |
| `trace` | `logs` | `/trace [limit] [type-filter]` | Show recent execution trace events for this workspace |
| `backup` | *(none)* | `/backup [path] [--include a,b] [--with-secrets]` | Snapshot all Velune state (sessions, config, providers, memory, trust) |
| `restore` | *(none)* | `/restore <archive> [--include a,b] [--overwrite] [--dry-run]` | Restore Velune state from a backup archive |
| `recover` | *(none)* | `/recover [id] [--all]` | Recover an unsaved session left behind by a crash |
| `stats` | `usage` | `/stats` | Show this conversation's tokens, cost, context, requests and tools |
| `rig` | `hardware` | `/rig` | Show this computer's CPU, GPU, memory, disks and runtime |
| `history` | `hist` | `/history` | Show REPL command execution history |
| `session` | `s` | `/session [list\|resume <id>\|summary <id>\|save\|export\|import <path>\|rename <id> <title>\|search <query>]` | Pick, resume, save, export, import, rename, or search sessions (no args = interactive picker) |

> `/backup` never writes API keys to the archive unless you pass
> `--with-secrets`, which prompts for a passphrase and encrypts them with
> AES-GCM. `/restore` supports the same `--include a,b` subsystem filter
> as `/backup` (valid names: sessions, config, providers, memory, trust).

---

## Alias quick lookup

<details>
<summary><strong>Every alias, alphabetically</strong> — click to expand</summary>

| Alias | Command | Alias | Command |
| --- | --- | --- | --- |
| `?` | `/help` | `hist` | `/history` |
| `appearance` | `/theme` | `job` | `/jobs` |
| `auth` | `/connect` | `login` | `/connect` |
| `cfg` | `/config` | `logs` | `/trace` |
| `cls` | `/clear` | `m` | `/model` |
| `cog` | `/index` | `mem` | `/memory` |
| `cognition` | `/index` | `mr` | `/pr` |
| `crash-reports` | `/crashreports` | `pl` | `/plugin` |
| `ctx` | `/context` | `plugins` | `/plugin` |
| `d` | `/diff` | `proj` | `/project` |
| `dash` | `/dashboard` | `pull-request` | `/pr` |
| `diag` | `/doctor` | `q` | `/exit` |
| `download` | `/pull` | `quit` | `/exit` |
| `f` | `/fork` | `res` | `/resource` |
| `fresh` | `/new` | `resources` | `/resource` |
| `get` | `/pull` | `s` | `/session` |
| `gh-issue` | `/issue` | `sb` | `/sandbox` |
| `gl-issue` | `/issue` | `skill` | `/skills` |
| `gp` | `/push` | `status` | `/dashboard` |
| `h` | `/help` | `usage` | `/stats` |
| `hardware` | `/rig` | `workspace` | `/project` |

</details>

---

## Adding your own commands

Two extension points, no core code changes required:

1. **File-based commands** — drop a TOML file describing a command into
   your workspace or user config; `FileCommandLoader` picks it up at
   startup alongside the built-ins.
2. **Declarative plugins** — a `plugin.json` manifest plus a `commands/`
   directory ships one or more slash commands (and optionally skills,
   hooks, and MCP servers) as a unit. A plugin is a directory with a `.velune-plugin/plugin.json`
   manifest; Velune looks for plugins in `<workspace>/.velune/plugins/` and `~/.velune/plugins/`, and
   `/plugin list|enable|disable|reload|show` manages them. See [development.md](development.md) for the
   extension points.

Both are loaded into the same `SlashCommandRegistry` used by built-ins, so
they get tab-completion, palette search, and `/help` listing for free.

---

Back to [reference.md § Commands](reference.md#commands).
