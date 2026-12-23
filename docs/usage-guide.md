# Usage Guide

*Practical guidance for getting good results out of Velune CLI day to day.*

This guide explains how to work with Velune: what to do first on a new project, how to
choose a model and a level of autonomy, how to review changes, and what to check when
something looks wrong. It assumes Velune is already installed (see the
[reference](reference.md#installation)). For the exact syntax of every REPL command, see
[Slash Commands](slash-commands.md); for how the codebase is put together, see the
[Development Guide](development.md).

---

## Returning to Velune

Velune restores your theme and selected model. In a trusted workspace it also
resumes the last completed conversation for that workspace when the model
and provider still match. Use `/new` for a fresh conversation. Interrupted
sessions remain available through the existing recovery flow.

Open `/model` to see changes to local Ollama stores. The picker checks files
while open. Use `/disconnect ollama`, `/disconnect cloud openai`, or
`/disconnect <provider-id>` to disable a provider without deleting keys or
model files. Use `/connect <provider-id>` to enable it again. For a running
service, use `/disconnect mcp <name>` or `/disconnect resource <id>`.

Type `/stop` in the fullscreen composer or press Ctrl+C to interrupt the
foreground task. In plain mode use Ctrl+C while output is streaming.
Background jobs remain under `/jobs`. Use `/config` to inspect the essentials.

In the fullscreen UI, press Ctrl+L to redraw the screen. Errors and messages that would
otherwise draw over it are written to `~/.velune/logs/terminal.log`, with secrets masked.

## Contents

- [The shape of a session](#the-shape-of-a-session)
- [1. First session on a new project](#1-first-session-on-a-new-project)
- [2. Picking a model](#2-picking-a-model)
- [3. Choosing how much Velune may do](#3-choosing-how-much-velune-may-do)
- [4. Choosing how a task runs](#4-choosing-how-a-task-runs)
- [5. Reviewing what changed](#5-reviewing-what-changed)
- [6. Making Velune remember your codebase](#6-making-velune-remember-your-codebase)
- [7. Working across multiple projects](#7-working-across-multiple-projects)
- [8. Extending Velune for your team](#8-extending-velune-for-your-team)
- [9. Connecting external tools](#9-connecting-external-tools)
- [10. Diagnosing problems](#10-diagnosing-problems)
- [11. Recovering from a bad state](#11-recovering-from-a-bad-state)

---

## The shape of a session

Most sessions follow the same loop. Each step has a section below, and you can skip steps
you do not need: a quick question needs neither an index nor a council.

```mermaid
flowchart LR
    A["Set up once<br/>velune init, connect a model"] --> B["Index when useful<br/>/index quick, standard, deep"]
    B --> C["Choose autonomy<br/>/manual, /plan, /auto"]
    C --> D["Give a task<br/>just type it"]
    D --> E["Review<br/>/diff, /rewind"]
    E --> D
    E --> F["Memory carries over<br/>to the next session"]
```

A short example of the loop, in the REPL:

```text
/index standard            # build the symbol index (one time, then kept fresh)
/model use <id>            # pick a model you have connected
add input validation to the signup handler
/diff                      # see what changed on disk
/rewind                    # undo the file changes from the agent's last turn
```

In the default Manual mode, Velune shows each change and waits for your approval before it
touches a file, so `/diff` mostly confirms what you already accepted.

---

## 1. First session on a new project

```bash
cd your-project
velune init      # one-time: project configuration, .veluneignore and a first index
velune           # opens the REPL; asks whether to trust a new folder
```

The REPL opens immediately. In a folder it recognises as a project it also starts an index in the
background, which you can turn off with `[workspace] index_on_init = false`. Run `/index` yourself,
sized to what you are about to do, when you want a particular depth:

| Command | Cost | Use for |
| --- | --- | --- |
| `/index quick` | Seconds | Manifest-only scan: quick orientation, "what is in this repo" |
| `/index standard` | Depends on repository size | Full symbol index: most day-to-day work |
| `/index deep` | Slowest | Symbols, import graph and relationships: refactors, blast-radius questions |

> `/index` is the primary command; `/cognition` and `/cog` still work as aliases for
> backward compatibility. `/index status` shows freshness, and `/index rebuild` forces a
> full rescan.

`velune init` also writes a `VELUNE.md` when the project has none: standing instructions
(commands, conventions, things to avoid) that Velune sends with every turn. It reads `AGENTS.md`
and `CLAUDE.md` too, plus `~/.velune/VELUNE.md` for preferences that apply everywhere. Run `/init`
to draft one inside the REPL, and type `# <note>` at the prompt to append a note to it.

Without an index, chat and `velune run` still work; they just start with less repository context
(see [Choosing how a task runs](#4-choosing-how-a-task-runs)).

Once you have indexed, most of the upkeep happens off the prompt path: a background engine
watches the filesystem and keeps the index current incrementally, without re-scanning the
whole repository on every turn. `velune status` shows what is indexed and how fresh it is.

---

## 2. Picking a model

Run `/connect` to find or add models: pick Ollama or LM Studio to find what is already available locally
(including models on an external drive), or pick a cloud provider and paste its key (also
`velune provider add <id>` from the terminal). `/connect ollama <path>` goes straight to a folder.
Keys are stored encrypted (AES-GCM) in your user config directory. The encryption key lives
in your OS keyring, or is derived from `VELUNE_MASTER_PASSPHRASE` on headless machines. With
neither, it is a random key in a private file next to the store, which is weaker protection. Keys
are never written to `velune.toml`. Then `/model use <id>` (or the `/model` palette, or
Alt+Up/Down) switches the active model. If several providers have a model with that id, Velune
lists the full names to choose from, such as `ollama/<id>`, or `openai-compat/<id>@<address>` when
two of your own servers have it.

**When something is not reachable.** Velune tells apart "the key was rejected" from
everything else (offline, timed out, rate-limited, provider down, key not allowed to list
models). Only a rejected key is refused; otherwise the key is saved and re-checked
automatically. A local model whose server is stopped or whose drive is unplugged stays in
the list, marked unavailable with the reason. These commands handle those cases:

| Command | Use it to |
| --- | --- |
| `/model status` | See whether the active model is available, its endpoint or storage path, and which key is in use |
| `/model` | Refresh local files and select a model to recheck availability |
| `/connect ollama <path>` | Add an Ollama store folder (in place), or import a `.gguf` file or safetensors folder into Ollama (this copies it, and you are asked first) |
| `/model remove <id>` | Forget a model registration (model files are never touched) |

**Rule of thumb.** Local models are fine for explaining code and small edits. Keep your
largest or most expensive model for security reviews and cross-cutting refactors. A
`velune run` team makes several model calls, so do not use it for a one-line question.

Remember that a cloud model receives your prompt and the repository context Velune attaches
to it. The [reference](reference.md#local-and-cloud-providers) explains which providers keep
your data on your machine.

---

### What to expect from local models

Velune cleans up the reply of any Ollama model: tool calls written as text are run, thinking is hidden, and
stray markup is removed. It goes by the format, not the model's name, so custom models work too. It cannot make
a small model smarter, so the choice of model still matters for work on files.

| Reply format | Examples |
|---|---|
| Read by Ollama itself | qwen3.5, qwen3-coder, gemma4, ministral-3, devstral-2, gpt-oss |
| `<tool_call>` | qwen2.5, qwen2.5-coder, qwen3, hermes3, smollm2, granite4 |
| `[TOOL_CALLS]` | mistral, mistral-nemo, mistral-small, devstral |
| JSON with `parameters`, `<function=…>` | llama3.1, llama3.2, llama3.3 |
| `<\|tool_call\|>` | granite3.3, phi4-mini |
| `Action:` | command-r, aya-expanse |
| DeepSeek markers | deepseek-v3.1 |
| No tools: chat only | phi3, phi4, gemma2, gemma3, llama3, codellama, small deepseek-r1 |

In a test with Velune's tools on small models, `qwen2.5-coder:7b`, `qwen3:4b`, `llama3.2:3b`, `granite3.3:2b` and
`phi4-mini` read a file when asked. `mistral:7b` described the tool instead of using it, and `hermes3:3b` called it
incorrectly. Chat-only models cannot read your files; they ask you to paste the content.

**Context size.** For Ollama models, Velune picks the largest context window that still fits on your GPU, from
8,192 up to 131,072 tokens and never more than the model supports. A normal chat uses all of it; with a cloud
model it sends at most 16,384 tokens per request, because those are billed (`/mode max` lifts that). Larger windows would push part of the model onto
the CPU and slow it down. Without a GPU, or with Ollama on another machine, it uses 8,192. To choose yourself, set
`OLLAMA_CONTEXT_LENGTH` before starting Velune, or give one model its own value with `PARAMETER num_ctx 16384` in a
Modelfile. `/model` shows the size in use.

## 3. Choosing how much Velune may do

Velune can create, edit and delete files and run commands in your project. The **execution
mode** decides what it may do without asking. Press Shift+Tab to cycle modes, use the slash
commands, or start with `velune --mode manual|plan|auto`.

| Mode | Command | What happens |
| --- | --- | --- |
| **Manual** (default) | `/manual` | Reads and analyzes freely, and asks before every change. Related changes are shown together for one approval. |
| **Plan** | `/plan [task]` | Investigates and writes a plan to `.velune/plans/<name>.md` without changing project files. Then choose to keep, run, revise or discard it. You can also reply "approve" later to run it. |
| **Auto** | `/auto` | Creates, edits and deletes files and runs commands inside the project without asking, iterating (edit, test, fix) until the task is done. |

Which mode to use:

- **Manual** when you are learning how Velune behaves or working in code you care about.
- **Plan** for larger or riskier work where you want to agree on the approach first.
- **Auto** for well-understood tasks in a repository with good tests and version control,
  where you will review the result afterwards.

In Manual and Auto, Velune still asks before high-risk operations (such as `git reset --hard`,
`git clean`, force-push or recursive deletes); Plan refuses them. Changes outside the project
folder need your approval in Manual and are refused in Plan and Auto. Reading a secret asks in
every mode. These rules are enforced in the tool
layer, not only requested of the model. See [SECURITY.md](../SECURITY.md) for the details
and the limits.

---

## 4. Choosing how a task runs

Ordinary chat uses one model with tools. `velune run "<task>"` in your terminal gives the task
to a team of agents instead:

1. A **skill** is chosen: `coding`, `planning`, `review` or `research`. The skill sets the
   roles, their order and what the team delivers.
2. A **permission profile** is chosen. It decides which tools, files and MCP servers the team
   may use, from `answer-only` to `build-project`.
3. The team is shown to you (agents, stages, sub-tasks), then runs. Agents in the same stage
   work at the same time; agents that change files never do.
4. One agent, the lead, delivers the result. Changes go through your approval.

`/skills` lists the skills and profiles, and `/skills view <name>` prints one. Name them
yourself when you know better:

```text
velune run --skill review "check the permission gate for bypasses"
velune run --skill coding --permission read-only "add input validation to signup"
```

`--dry-run` changes nothing, whatever the profile says, and `--force` allows changes without asking. A run
stops at the time, model-call and token limits in the `[swarm]` section of `velune.toml`. You
can add your own skills and profiles; see [CONTRIBUTING.md](../CONTRIBUTING.md) for the file format.

To add a skill from inside the REPL, paste its contents or give its path:

```text
/skills create ~/notes/house-style.md
/skills use house-style tidy up the README
/skills delete house-style
```

`/skills create` with nothing after it opens a box that takes either form. Plain instructions are
enough: a skill that names no team runs as one read-only agent. Skills are saved in
`~/.velune/skills/`, and an existing one is never overwritten. With `--plain` the prompt takes one
line, so give a path there.

`/mode fast`, `/mode max` and `/mode normal` are separate: they set the model and context
size for the session.

Inside the REPL, `/review` uses a team too. `/review --bg` runs as a background job and
returns your prompt immediately. A background job only reads and answers. `/jobs` shows how
many jobs are running and lists them, `/dashboard` tracks progress, and the status bar shows a live `bg:N` counter.

---

## 5. Reviewing what changed

Velune edits files on disk rather than pasting diffs into chat. After a run:

- `/diff` shows the uncommitted changes in the working tree.
- `/rewind` undoes the file changes the agent made in its last turn: edited and deleted
  files come back, created ones are removed, moved ones return. A file you changed after
  the turn is left alone and reported.

The agent edits part of a file with `edit_file` rather than rewriting it, and keeps each
file's encoding and line endings. If you save a file while the agent is working on it, its
next change to that file is refused as a conflict and it re-reads the file first. See
[Filesystem tools](filesystem-tools.md) for the full list of tools and the safety model.

- `/review` runs the read-only review council on your uncommitted changes; `/review main`
  reviews the branch since `main`, `/review HEAD~3..HEAD` a range. Add `--bg` to run it in the background.
- `!git status` (or any `!<command>`) runs a command yourself, through the same permission
  checks, and shares its output with the model on your next message.

A council improves the odds of a good answer but does not guarantee one. Read the diff
before you accept it, especially in Auto mode.

---

## 6. Making Velune remember your codebase

Tell Velune what it should know, and it carries over to the next session:

```text
/memory add Run the tests with make test
/memory add --user --pin Answer in British English
```

The first is saved for this project and recalled when a prompt is about it. The second applies to
every project (`--user`) and is sent with every message (`--pin`). `/memory` lists everything saved and
lets you edit, pin or delete it.

Velune also remembers by itself:

- **Past sessions.** Your turns are recorded per project, with recognisable passwords and keys masked.
  Relevant ones are recalled by their words. With the optional `rag` extra, and Ollama running
  `nomic-embed-text`, they are recalled by meaning as well.
- **What the model saves.** The chat model may note a short fact about the project. You see each
  one, with the command that removes it. `/memory auto off` turns this off.

Turns you had with a local model are not recalled while a cloud model is active. Saved memories are
sent to whichever model you use.

Indexing separately builds a graph of the repository's files, symbols and imports, which
retrieval also draws on.

`/memory status` shows what is stored and why anything is off, and `/context` shows how many tokens
the current conversation uses out of the model's context window. If an answer seems to ignore something
it should know, try `/memory search <words>` first.

Long conversations do not have to end with `/new`. `/compact` folds older messages into one
summary and keeps the latest turns (add a focus, e.g. `/compact keep the migration details`), and
Velune does this on its own when the conversation passes 80% of the context window. With no model
available it falls back to a local digest instead of failing.

For multi-step work the model keeps a checklist with its `todo_write` tool; it appears under the
tool card and `/todos` shows it again.

To delete history, use `/memory forget session` for one session or
`/memory forget history --older-than 90` for everything older than 90 days. Saved transcripts are
separate files. See the [data inventory](data-inventory.md) for the categories covered by
`velune purge-data`.

> **How sources are chosen.** Which sources feed a given answer, and how much of each, is
> decided by intent-aware retrieval rather than a fixed mix. Keyword (BM25), vector and
> graph results are fused with weights chosen per intent (search-style prompts lean on
> keywords; refactors and dependency questions lean on the graph), then reranked
> heuristically.

In the terminal, `velune memory` has the same commands: `list`, `add`, `search`, `show`, `edit`, `forget` and `status`.
Use `/compact` in chat to summarize the current conversation.

---

## 7. Working across multiple projects

`/project list` and `/project open <path>` switch workspaces without restarting the REPL.
Each workspace has its own index, memory and MCP configuration. `/project add <path>`
registers a workspace you want to switch to later without opening it immediately. From the
terminal, `velune session list` shows saved sessions, and `velune session resume|delete <id>`
act on one.

---

## 8. Extending Velune for your team

There are three ways to add project- or team-specific behavior, roughly in order of how
much you want to share:

1. **File-based slash commands.** A TOML file defines a one-off command. This is the fastest
   to write, and it is not portable outside the repository unless you commit it alongside
   the code. A command whose action is `shell` runs through your shell with your
   privileges when you invoke it, so review these files before you use a repository you did
   not write.
2. **Declarative plugins.** A `plugin.json` manifest bundles commands, skills, hooks and MCP
   servers as one unit under `<workspace>/.velune/plugins/` (or `~/.velune/plugins/` for
   personal, cross-project plugins). This is best when you want to share a coherent bundle,
   because it is one thing to enable or disable (`/plugin`) rather than several loose files.
3. **Hooks.** External commands run on lifecycle events
   (`PreToolUse`, `PostToolUse`, `SessionStart`, and others), configured in
   `velune.toml [hooks]` or `.velune/hooks.json`. Use them for policy, such as "run a linter
   after every file write" or "block commits to `main`", rather than for new functionality.
   Project-level hooks load only in directories you have trusted.

See the extension-points table in the
[Development Guide](development.md#5-extension-points--the-design-pattern-behind-all-of-them)
for where each configuration file lives.

---

## 9. Connecting external tools

- **MCP.** To use Velune's tools from Claude Desktop, VS Code or another MCP-capable editor,
  run `velune mcp serve`. To pull tools *into* Velune from an external MCP server, declare
  it in `.mcp.json` and use `/mcp connect <name>`. See [mcp.md](mcp.md) for trust gating and
  transport details. Outbound connections are trust-gated per workspace, so a repository you
  have not explicitly trusted will not silently load its `.mcp.json`.
- **Application integrations.** Velune can work with Docker, HTTP APIs, PostgreSQL, MySQL /
  MariaDB, Supabase and its own background processes. Run `/resource discover` to see what a
  project uses and `/resource configure <id>` to store a database or HTTP credential
  (encrypted; the model sees only its name). Connector actions follow your execution mode like
  any other change: reads run, Manual asks before a change, Plan refuses it, and Auto still
  asks for destructive operations and for anything the task did not create. The agent enables
  only the integrations a task needs; set `resources.expose_to_model = false` in `velune.toml`
  to keep them away from the model. In a `/review` run with the `integrations` profile every agent
  can read through them and only the lead can change anything; `velune ask`, `velune run` and
  MCP runs do not get them. Guides: [Docker](docker.md), [databases](database.md),
  [HTTP and API testing](http.md); how connectors are authorized is in the
  [development guide](development.md#resource-connectors-and-the-authorization-pipeline).
- **GitHub and GitLab.** `/push`, `/pr` and `/issue` use the same git and REST integrations
  as the git tools. They need no separate setup beyond a configured `git` and, for pull
  request and issue commands, a token available to the underlying REST client.

---

## 10. Diagnosing problems

Start with `/doctor` (in the REPL) or `velune doctor` (in the terminal). Both check the
installation, providers, storage, configuration and the council's skills; the terminal run also
checks memory health. `velune doctor --fix` remediates what it safely can, and `--perf` times
startup. More specific checks:

- `/stats` shows what this conversation has used: tokens, estimated cost, how full the context window was on the last
  request, requests, model speed and tool calls. It starts over with `/new`. `≈` marks numbers Velune had to estimate
  because the provider reported none. Council runs and `/compact` summaries are not included; `velune usage` has the
  totals of all sessions.
- `/rig` shows this computer's processor, graphics cards, memory, disks, operating system and runtime, and what size of
  local model it suits. Parts that cannot be read say "not detected". It leaves out the computer's name and serial
  numbers, but disk mount names are shown.
- `velune provider status` checks every configured provider.
- `velune logs` and `velune logs live` show recent or streaming execution events read back
  from the trace log. `velune logs --type permission` shows the approval decisions.
- `velune status` shows index freshness, file and symbol counts, and workspace health, read
  from on-disk state.
- `velune pipeline trace "<query>"` traces a query through the retrieval pipeline (lexical,
  vector and graph hit counts, timings, fusion).

`velune status` and `velune logs` exist so you can show, to yourself or someone else, that
indexing or a tool call really happened, and not only that a command returned success.

**Which check first?** If Velune seems to be ignoring something you said earlier in the
session, check `/context` first (is the conversation near the model's limit?) and `/memory`
second (was anything persisted?).

---

## 11. Recovering from a bad state

`velune backup`, `velune restore` and `velune recover` cover the "something went wrong"
cases:

- `recover` is designed for the REPL-crash case, using a per-turn autosave that the REPL
  keeps automatically.
- `backup` and `restore` are the manual, explicit path for moving or restoring the full
  state (sessions, config, providers, memory, trust) as one archive. They are useful before
  a risky operation such as `velune purge-data`, or before upgrading Velune itself.

Restore only archives you made yourself: an archive carries the workspace trust list. See
[SECURITY.md](../SECURITY.md#backup-and-recovery-secrets).
