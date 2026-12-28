# Changelog

All notable changes to this project will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Security

- HTTP requests no longer carry a cookie along when a server redirects to another port on the same host.

### Added

- `velune upgrade` does the same as `velune update`. Add `--check` to only look for a newer version.
- **A plan can be continued after Velune was closed or crashed.** `/plan --status` lists saved plans with their failed
  checks and open checklist items, and `/plan --resume [name]` opens one again. You still approve it before it runs.
- `/config websearch mdn` searches MDN Web Docs for HTML, CSS and JavaScript. It needs no key.
- The model can make up to 16 replacements in a file with one edit. You review one diff, and if any replacement does not
  match, the file is not changed.
- The model can look at the structure of a JSON, YAML, XML or CSV file without reading its values, and list the names in
  a `.env` file without the values. Reading a `.env` file still asks first.
- For a local preview, Velune can find a free port and check that the server it started is the one answering.
- HTTP results show whether each cookie is set as Secure, HttpOnly and SameSite, without showing its value.
- When a command fails, the model gets the files and lines named in its output.

### Changed

- The home screen appears on every start, not only the first.
- Velune no longer lists the local tools it found at startup. `/resource status` shows them.
- A plan is not marked complete while a check such as `pytest` or `npm test` still fails or its checklist has open items.
- Velune says so when a model rejects tools and the chat continues without them. Other errors no longer turn tools off for
  that model.
- Suggested commands follow the package manager named in `package.json`, and Bun lock files are recognized.
- The command palette lists the subcommands of `/mcp`, `/plan` and `/crashreports`.

### Fixed

- A background command that fails is shown as failed instead of completed.
- On Windows, the message for a stopped Docker says how to start Docker Desktop.

## [0.9.14] - 2026-12-27

### Security

- Postman verification uses a per-connector authentication tag. Saved connection names stay out of debug logs,
  and terminal streams retained after the full-screen UI exits continue to redact credentials.

- **`docker compose up` can no longer skip the safety check through a second file.** Velune checked only the main
  Compose file, but Docker also reads `compose.override.yaml`, the files named in `COMPOSE_FILE` and files in a parent
  folder. In Auto mode, such a file could start a container with full access to your computer without asking. Velune now
  checks every file Docker would use and gives Docker exactly those. A Compose file outside the project is refused in
  Auto mode and asks in Manual mode, and Compose files from a web address are not started.
- **Auto mode asks before it starts a Compose project that opens a port to your network**, uses `use_api_socket` (control
  of Docker) or uses `provider` (runs a helper program on your computer). `8080:80` opens the port on every network
  connection, so it asks. `127.0.0.1:8080:80` keeps it on this computer and does not. It also asks for a build that
  uses your computer's network or gets extra rights, and for `privileged: true` written inline in a build or a hook.
- **A project you have not trusted can no longer loosen Velune's safety settings.** Its `velune.toml` or `.env` could
  start Velune in Auto mode, add programs to the allowed list or change web, Docker and other settings, even after you
  answered No to the trust question. Until you trust the folder, such a file can only change harmless settings or make
  Velune stricter, and your own settings stay in force. Velune names what it ignored. If you use a project
  `velune.toml` for these settings, run `velune trust add` in that folder.
- **On Windows, `gcc`, `g++`, `clang` and `clang++` may now run from the default MinGW and MSYS2 folders**
  (`C:\MinGW`, `C:\MinGW64`, `C:\msys64`). Other programs in those folders are still refused. This loosens the check
  against swapped programs, because those folders can often be changed without administrator rights.

### Added

- Connect to a named MariaDB profile with `/resource connect mariadb reports`. Hosted connections support
  certificate verification and read-only access through the shared MySQL connector.
- Supabase accepts publishable and secret keys alongside legacy keys. Velune checks the project's Data API
  before replacing a saved connection and keeps privileged keys out of ordinary reads.
- NVIDIA Build users can discover hosted models and verify API keys through the NVIDIA NIM integration.
- MCP tool discovery follows the active workspace. Approved integrations also work in `ask` and `run`.

- **Velune finds Docker, PostgreSQL, MySQL and Postman on your computer and connects to what it can.** The welcome
  screen lists them. Docker connects when it is running. A database on this computer connects with a password you
  saved or, in a trusted project, the one in its `.env`. For the rest, `/resource connect <id>` asks once for the
  password or key. Set `auto_connect = false` under `[resources.postgres]` or `[resources.mysql]` to turn this off.
- **Postman.** With an API key, Velune lists your collections and environments and imports a collection to run it. It
  also finds Postman files exported into the project. It changes nothing in your Postman account.
- Requests can use `{{$guid}}`, `{{$timestamp}}`, `{{$isoTimestamp}}` and `{{$randomInt}}`.
- `/skills create` adds a skill from pasted contents or a path, `/skills view` and `/skills delete` show or remove one,
  and `/skills use <name> <task>` runs one inside the REPL. `/skills show` still works.
- A skill file needs no `team`: without one, a single read-only agent follows its instructions.
- `/jobs` says how many jobs are running, waiting and finished.
- Diagrams in replies are drawn instead of shown as source code. Lists such as `[A] --(feeds)--> [B]` and Mermaid
  flowcharts become a tree, and boxes drawn with `+---+` get straight borders. A drawing Velune does not fully understand
  is shown as written, in the same frame.
- After writing a plan, Velune asks what to do with it: keep, approve and run, revise or discard.
- `/mode manual`, `/mode plan` and `/mode auto` switch the permission mode, and `/mode` shows both kinds of mode.
- `g++` and `clang++` are on the default list of programs Velune may run.

### Changed

- Sessions and command history follow the active project. The setup guide appears on first use.
- Platform wheels bundle the native engine for Windows, Linux and macOS.

- The PostgreSQL and MySQL drivers are part of the normal install. The `postgres` and `mysql` extras still work but add
  nothing. PostgreSQL is not available on Windows on ARM64.
- Velune asks whether you trust a project when its `.env` names a database on this computer.
- `/resource configure` connects after saving.
- The status bar starts with Manual, Plan or Auto, and shows the speed mode only when it is fast or max.
- Headings, lists, quotes and code in replies use the colours of the active theme.
- A plain "yes" approves a waiting plan.

### Fixed

- **The question about trusting a folder no longer takes what you are typing.** At startup it could open a moment after
  the input line, most often on a slow computer or with Ollama stopped, and your message went into the question. It is
  now the first thing shown.
- **The screen no longer freezes for a second or more at startup.** Velune loaded the same security certificates again
  for every connected provider while the screen waited. It now loads them once, in the background.
- **`/connect` opens at once.** The screen froze for about a second while Velune checked whether Ollama and LM Studio
  were running. The list now shows `checking…` until they answer.
- **The welcome screen no longer disappears by itself.** Now and then a "Repository detected" line replaced it at
  startup, even in an empty folder.
- **Importing a Postman collection no longer drops parts without saying so.** Logins set on a folder, repeated query
  parameters, path variables such as `:id`, variables built from others and JSON bodies with unquoted variables now
  work, and everything left out is listed. Variables that look secret are no longer written to the imported file.
- A request with an unknown `{{variable}}` is refused instead of sent with the braces in it.
- **On Windows, the output of commands is no longer garbled or lost.** Characters such as `✓` came out wrong, and
  others, such as the corner of a drawn table, made the whole output disappear although the command had succeeded.
- **Docker builds and Compose use the open project's folder.** After `velune -w` or a project switch, they used the
  folder Velune was started in, so the wrong project could be built or started.
- `/jobs cancel` and `/index cancel` no longer report success for a job that had already finished, or relabel it as
  cancelled. A job name containing square brackets no longer breaks the `/jobs` table.
- `velune purge-data -c skills` also removes `~/.velune/skills/`, which it left behind.
- A skill or permission file saved with a byte-order mark (some Windows editors add one) loads.
- **A plan is marked complete only if the turn finished and changed or ran something.** Otherwise it is paused, with the
  reason. A plan interrupted with Ctrl+C or by an error is paused too; it stayed unlocked, so the next message could
  change files without a new approval.
- A second plan that the model printed as text is saved instead of lost. `/new`, `/fork`, resuming a session and
  switching projects no longer carry the old plan along.
- After switching projects, the permission check used the previous project's folder until Velune was restarted.
- Velune no longer asks you to approve a command that it then refuses to run. The refusal now says what is wrong: the
  program is not allowed, the folder does not exist, or several commands were joined with `&&`.
- `git add .` and `ruff format .` were refused as dangerous commands.
- A command in a folder outside the project runs once you have approved that folder.
- Models running on the Velune engine are shown by their normal name, such as `lfm2.5:8b`, on the home screen, in the
  status bar and in messages. The engine's internal id was shown instead.

## [0.9.13] - 2026-12-22

### Security

- **An OpenAI key can no longer reach other vendors.** With no key of their own, the Groq, xAI,
  OpenRouter and Meta adapters picked up the OpenAI key and would have sent it to that vendor.
- **Passwords and API keys in chats are masked before they are stored in history.** They were kept as typed. History
  from earlier versions is masked in the background on the first start.
- Turns held with a local model are no longer recalled while a cloud model is active.
- Background summarising, which could have sent part of a local chat to a cloud provider, is removed.
- Deleting a session's history now also deletes its search vectors. They were kept and could be recalled.
- **Pressing Esc on a high-risk or outside-the-project request now refuses it.** It was treated as "allow once",
  so the action ran although the screen said "Esc cancel". The highlighted "No" and Ctrl+C always refused.
- `web_search` unwraps redirect links only from DuckDuckGo itself. It also accepted lookalike hosts such as
  `evilduckduckgo.com`.
- **Auto mode now asks before commands that change things outside the project.** `find -delete`,
  `npm unpublish`, `cargo yank` and, if you added them to `allowed_executables`, tools such as `terraform`,
  `kubectl` and `aws` were treated like an ordinary edit and ran without asking. Read-only uses such as
  `terraform plan` and `kubectl get` are unchanged.

### Added

- File and tool use with Hugging Face and NVIDIA NIM models that support it.
- **Velune connects to a running local Docker by itself.** The Docker SDK is now installed with Velune,
  so `velune-cli[docker]` and `/resource connect docker` are no longer needed. A remote daemon is only
  contacted when used. Turn it off with `auto_connect = false` under `[resources.docker]`.
- Git and Docker are found in their standard install folders when they are not on `PATH`.
- `velune doctor` reports whether Docker is running, stopped or missing.
- **Velune engine (experimental, Windows x64, no download yet).** `/connect velune-engine` runs mixture-of-experts models
  larger than the GPU by streaming them from RAM and SSD. See `NOTICE` in that release for engine attribution.
  Its source is not part of this repository, so there
  is nothing to build from a checkout. Velune starts it on
  loopback with a random token and stops it on exit. Only `inkling-2-mini` has been tested end to end.
- `velune models resources` previews machine-specific RAM and VRAM budgets. Use `--save` to apply
  them to the private engine. The optional `[nvml]` extra enables NVIDIA activity monitoring,
  round pacing and energy measurements where supported. Expert balancing can shift eligible
  cache misses to the CPU and withdraw that preference when decoding slows down.
  Pacing can reduce throughput. GPU savings against Ollama remain unverified.
- **Tell Velune what to remember.** `/memory add` saves something for this project, `--user` for every project, and
  `--pin` sends it with every message. `/memory` opens a browser to edit, pin, move or delete what is saved, and
  `velune memory` does the same in the terminal.
- **The model can save short facts about the project by itself**, in every mode. Each save is shown with the
  command that removes it. `/memory auto off` turns this off.
- `/memory forget` deletes one memory, a session's history, or history older than a number of days.
- **`/rig` shows this computer's hardware**: processor, every graphics card with its memory and driver, RAM, disks,
  operating system and runtime, plus what size of local model it suits.
- Ten new themes: Graphite, Abyss, Verdigris, Orchid, Solstice, Glacier, Ember, Mulberry, Lichen and Nocturne.

### Changed

- Hugging Face now uses Inference Providers and lists the models it can serve, not the ones in the
  local cache.
- Model lists for Together AI, Fireworks, xAI, DeepSeek, Cohere and Hugging Face are read from the
  provider. The built-in fallback lists are updated, and retired models are gone from them.
- A health check of Anthropic no longer makes a billed request.
- **Token counts now include what was sent to the model.** Streamed replies counted only the text that came back, so
  the line under each reply, `/stats`, `velune usage` and the cost estimates were far too low. Expect higher
  numbers. Velune now uses the provider's own counts where the stream carries them and marks estimates with `≈`.
- **`/stats` is redesigned** and covers the current conversation: tokens in and out, estimated cost, context used by
  the last request, failed requests, model speed, and tool calls by result. It starts over with `/new`; the
  uptime and tool count did not. A model without a known price is named as such instead of counting as free.
- **`/memory clear` and `velune memory inspect|clear` are replaced** by `/memory forget` and
  `velune memory list|forget`. `/memory clear` had no effect on what the model saw.
- Past sessions are recalled by their significant words. The search used the whole prompt as one phrase and
  almost never found anything.
- The five original themes have slightly lighter secondary, muted and error colours, so text is easier to read.
- Default installs keep keyword search without installing NumPy or rank-bm25. Keyword
  queries score documents containing the requested terms. The optional `[rag]` extra
  still installs NumPy for vector storage.
- **Indexing a repository is three to four times faster.** On Velune's own code (868 files), a first index
  went from 31 to 8 seconds (34 to 11 with the `[parsing]` extra), the background refresh after an edit from
  about 4 to 1 second, and reading the repository summary for a prompt from about 400 to 10 milliseconds when
  nothing has changed. The prompt-injection scan of indexed files makes exactly the same decisions as before.
- **Long tool results keep every field.** A long result used to be cut at a fixed length, so a noisy `stdout` could
  hide `stderr`. Structured results now keep all their fields and only the long ones are shortened.

- **Prompts keep their stable text first.** Instructions, the repository summary and the conversation now come before
  anything that changes each turn, and changes to the summary are sent as a short list after the conversation. This lets
  local servers and provider caches reuse more of the last prompt. In a six-turn test on a local model, later turns had
  11% fewer tokens to read again, but the total wait did not improve.

### Fixed

- **The full-screen terminal no longer breaks up after an error.** A failed background task used to
  leave the screen, print a raw traceback (secrets included) and wait for Enter. MCP server messages,
  warnings and other stray output could also draw over the screen. All of it now goes, with secrets
  masked, to `~/.velune/logs/terminal.log`, and a failed task is reported in one line. Ctrl+L redraws
  the screen.
- `auto_connect = true` under `[resources.*]` had no effect. It now connects at startup, for databases
  only in a trusted project.
- `/resource` tells a stopped Docker from a missing one, instead of showing an error for both.
- Git commands run by Velune can no longer take keystrokes meant for the prompt.
- **Switching projects now switches everything that belongs to a project.** Only memory and indexes
  moved. The previous project's hooks, MCP servers, plugins, custom commands, settings and "always
  allow" approvals stayed active in the next one, and the new project's own never loaded.
- **`/project` accepts quoted paths,** as Windows' "Copy as path" gives them, and takes a relative path
  from the open project.
- **Custom commands in a trusted project printed over the input box.**
- **`@file` mentions read files as UTF-8.** On Windows, non-ASCII text could reach the model garbled.
- **`velune run` now exits with code 1 when it fails.** A missing setup, a routing error or a failed
  or stopped run exited 0, so scripts read it as success.
- DeepSeek, Mistral and Cohere models never appeared in the model list after connecting a key.
- A model that thought for more than 30 seconds could be timed out and its request sent again.
- **Tool use failed on the second request** with Anthropic (the prompt cache dropped the tool calls),
  Gemini 3 and later (thought signatures were dropped) and DeepSeek (reasoning was dropped).
- Every request to current Claude models failed because `temperature` was sent.
- GPT-6 models could not use tools, and were sent parameters they reject.
- Cohere lost nested tool parameters. It now uses Cohere's OpenAI-compatible API.
- Mistral, DeepSeek and Cohere reported rate limits and rejected requests as temporary failures, and
  retried them.
- An error sent in the middle of a streamed reply was ignored, leaving a cut-off answer.
- `/connect openrouter` accepted any key.
- **Some Ollama models wrote a whole file as one line**, with `\n` where each line break belonged,
  which also made their edits fail to match.
- A reply with tools from a local model was cut off at a quarter of its window (682 tokens in a
  4,096 window), so a file could not be written. It may now use the room the window has left.
- A reply cut off at the length limit ended the turn without saying that nothing was changed.
- A local model that failed to load or crashed was treated as having no tool support, or gave an
  empty reply, and could not edit files for the rest of the session.
- `/memory`, `velune memory` and `velune doctor` always reported 0 past sessions and 0 indexed items.
- Pickers keep up with a theme change, and their descriptions are readable instead of using the border colour.
- Themes show their exact colours on macOS and Linux terminals that support them.
- The MCP tool `velune_search_memory` always returned nothing.
- **`/exit` ends Velune even when the network is unresponsive.** After "Goodbye", the process could stay for ten
  seconds or more, waiting for a DNS lookup made by the update check or the saved-key check.
- **Saved API keys stay readable on systems without a keyring.** Where Python cannot read a network card's address
  (containers, some virtual machines), the encryption key was different in every process, so a key was saved and
  then lost. Velune now keeps a random key in `master.key` next to the store. Older stores still open and move over on
  the next save. A store whose key is already lost can be moved aside with `velune provider repair`.
- Saving a key from a script on Windows no longer waits for a passphrase nobody can type.
- **An OpenAI-compatible server is no longer mistaken for vLLM or Docker, or listed twice.** An error page counted as
  proof of the server's kind, and the guessed names (`vllm`, `docker`, ...) had no adapter, so the model could not be used.
- **Chat goes to the server a model was found on.** Every OpenAI-compatible model was sent to the configured address
  (port 8000 by default). The same model on two servers is now two models, named `openai-compat/<model>@<address>`.
- **A model name that several providers share is not guessed any more.** `velune models use`, `/model` and `/retry` list
  the full names (`ollama/<model>`) to choose from. A saved model is never swapped for one with the same name from
  another provider, and an id that is not a provider is never saved as the default.
- `velune provider add` for a local server that does not answer, `velune provider repair` when the keyring is locked, and
  `velune init --provider` with an unknown provider now exit with code 1.
- **SOCKS proxies work in a default install** (it now includes `socksio`), and requests to models on your own computer
  no longer go through the proxy.
- `velune init` and `velune workspace init` create a `.gitignore` with `.velune/` when the project has none.
- **Ollama models no longer answer in raw JSON, tags or `<think>` text.** Velune now recognises every tool-call
  format found in the Ollama library (Qwen, Hermes, Mistral, Llama, Granite, Phi, Command R, DeepSeek and more),
  whatever the model is called, and runs the call instead of printing it. Answers wrapped in a made-up tool
  (`{"name": "answer", ...}`) are unwrapped, and thinking and stray end tokens are hidden.
- **Local models answer simple questions instead of calling a tool.** They are told to reply in plain text unless
  the request needs the workspace, and a bare greeting offers no tools. Models without tool support are told so,
  rather than inventing file contents.
- **Ollama models are no longer limited to 4,096 tokens of context.** Velune picks the largest window, from 8,192
  to 131,072 tokens, that keeps the model on the GPU, and asks Ollama for it; before, Ollama silently dropped the
  start of longer conversations. On an 8 GB card `qwen2.5-coder:7b` gets 24,576 and `mistral:7b` 12,288. `num_ctx`
  in a Modelfile or `OLLAMA_CONTEXT_LENGTH` overrides it. The prompt budget now also counts the tool definitions.
- **Local models use their whole context window in normal chats.** Normal mode stopped at 16,384 tokens even when
  the model ran with more. Cloud models keep that limit, since every token is billed; `/mode status` shows the
  real number. Models with sliding-window attention also get larger windows, because their memory use was overestimated.
- **Setup no longer starts again on every launch** for people who use only local models and have not started the
  server yet. It also checks llama.cpp, OpenAI-compatible servers and the Velune engine, which always showed
  "not detected", and no longer asks whether to index the project and then ignores a "No".
- Ollama model folders written only in Ollama 0.40's newer format are found, and picking a folder such as
  `D:\Ollama` uses the `models` folder inside it when that is where the models are.
- Messages for a missing Google or OpenRouter key named a command that does not exist.
- The installers warn when another copy of Velune comes first on your `PATH`.
- **`/history` and the grey suggestions from earlier messages work in the normal full-screen view.** Nothing you
  typed there was ever saved. Messages that contain a key or token are not written to the history file.
- **Scans no longer report Ollama as offline on a busy computer**, which hid every local model. `models scan`, `ask`
  and `provider status` are also faster: local server ports are checked at once instead of one after another.
- `velune doctor --fix` on a uv install no longer adds uv's private folder to your `PATH`, and the hint for a missing
  `velune` command is the right one for uv.
- Closing the `/pull` or `/model` picker no longer leaves parts of it on screen.
- `/websearch`, `/theme` and `/crashreports` show their options, `/index quick` no longer prints raw data, and cancelling
  an Alt+Up/Down model switch that cannot work keeps the model you had.
- `velune backup --with-secrets` without a terminal stops with a message instead of waiting forever.
- **`/compact` works on small context windows.** The text sent to be summarized now fits the model's window, and
  the summary records which files are being edited and what was already tried. Automatic compaction also counts
  the session mode's limit, so older messages are summarized before they would be dropped.
- **Approval questions no longer cover what they ask about.** They floated over the top of the conversation, which
  could hide the diff or command you were approving. They now open below it, with their full text.
- A command typed within a second of pressing Esc keeps its `/` instead of being sent to the model as a message.
- `velune ask` with no provider set up shows how to fix it once, not a second "Council Failed" panel as well.
- **Models with a 4,096-token window work again.** Velune's 27 tool definitions nearly filled it, and recent Ollama
  versions refuse a prompt that is too long, so every message failed. Windows under 8,192 tokens now get the seven
  basic tools (read, edit, write, search, list, run a command, write a plan), and under 4,096 plain chat.
- **Large local models get time to load.** Velune gave up on Ollama, LM Studio and llama.cpp after 30 seconds without
  a token, and each retry restarted the load, so a big model on a slow drive could never answer. It now waits up to
  5 minutes. Ctrl+C still stops it at once.
- A blank reply caused by Ollama discarding a call to an unknown tool is asked once more without tools.
- Code blocks and JSON answers from Ollama models appear as they are written, not only when the reply ends.
- **Wrong symbols in files with non-ASCII text, with the `[parsing]` extra.** One accented letter, arrow or emoji
  shifted the names of every class and function after it, and dropped imports from the dependency graph.
  Indexes built by earlier versions are rebuilt once, automatically.
- **The prompt no longer freezes for 2 to 4 seconds while a repository is first indexed.**
- **The saved import graph stays complete after edits.** The first edit in a new session used to replace it with
  the edited files' own imports, and editing a file dropped the imports pointing at it.
- Ending a session no longer writes every turn of the conversation to episodic memory a second time.

### Removed

- **The `/security-review` slash command** and its `/secreview` alias. `/review` still runs the
  review team, which includes a security reviewer.
- **The `/council` slash command** and its `/c` alias, including `/council show` and
  `/council models`. Agent teams still run through `velune run`, `velune ask` and `/review`.
  Set per-role models under `[swarm.models]` in `velune.toml`.
- Code that nothing called, including the pull request read and list methods and the issue comment
  method of the GitHub and GitLab clients. No command or tool behaves differently.
- `velune mcp serve` no longer lists `sampling` among its abilities. That request goes from a server to its
  client, so no client could use it.
- **Commands that did the same as another one.** Typing an old name tells you what to use.

  | Removed | Use |
  | --- | --- |
  | `health`, `doctor network`, `doctor providers`, `provider test all` | `provider status` |
  | `doctor check` | `doctor` (its `--json` is now always the full report) |
  | `logs recent` | `logs` |
  | `quota` | `usage --budget <usd>` |
  | `onboard` | `setup`, which now also continues an unfinished setup |
  | `provider edit`, `provider api` | `provider add`, `provider inspect` |
  | `provider backup`, `provider restore` | `backup --include providers --with-secrets`, `restore` |
  | `models refresh` | `models scan`, which now saves the list |
  | `models health`, `models scan --probe` | `models benchmark` |

  `provider backup` never worked: it crashed before writing the file. `/delete` lost its aliases `/remove` and `/rm`,
  which were easy to confuse with `/model remove` (that one keeps the files).
- The question after `velune models benchmark` that saved role assignments nothing read.
- Code that nothing ran: unused type modules (`core/types/agent`, `task`, `memory`), the old orchestration
  schemas, the unused JSON log formatter and trace logger, the write-only council-era analytics store
  (`telemetry/cognition.py`) with the SQLite manager only it used, and about 70 unused functions and methods.
- `velune doctor --fix` no longer creates an unused `velune_cognitive_core.db` in the current folder's `.velune/`.
- **`velune daemon`.** Its background server answered `ask` with a placeholder and did nothing else useful.
- **The lineage memory tier.** Nothing ever wrote to it, so it only read an empty database. Memory now has
  three tiers: working, episodic and semantic.
- Startup model probes that could never run (they looked providers up in an empty container). Cached
  scores from `velune models benchmark` are still applied.
- The unused event-bus queue and dispatch loop (events were always delivered inline), and the write-only
  retrieval feedback recorder.
- The `velune memory compact` placeholder, duplicate episodic store wiring, and unused synchronous retrieval and
  bootstrap helpers. Interactive `/compact` still summarizes the current conversation.

## [0.9.12] - 2026-12-17

### Added

- **`delegate`: read-only subagents the model starts itself.** In chat, the model can hand a self-contained
  research question to a subagent that runs its own bounded tool loop (8 turns, 3-minute limit) with read-only
  local tools only — no writes, commands, network or further delegation — through the same permission gate.
  Only its answer (capped) returns, keeping long explorations out of the main context. Provider errors and
  timeouts come back as a tool error; Ctrl+C stops it with the turn. Council runs and background jobs do not
  get the tool.
- **`web_search` tool, off by default.** `/websearch on` lets the model search with DuckDuckGo (no key);
  `/websearch brave` (needs `BRAVE_API_KEY`) and `/websearch searxng` (your own server, `[web] searxng_url`)
  are alternatives. While search is off the tool is not offered at all, so nothing leaves the machine; when on,
  MANUAL mode asks before each query. Offline, timeouts, rate limiting and unreadable pages return a readable
  tool error instead of failing the turn.
- **Piped input for `velune ask` and `velune run`.** `git diff | velune ask "review this"` sends the prompt and
  then the piped text; `-` or no argument makes stdin the prompt. Stdin is read only from a real pipe or file
  (never an idle non-terminal, which would hang), capped and decoded leniently. With piped input `run` denies
  approval prompts instead of reading EOF (use `--force` or `--dry-run`), and a cost prompt needs `--yes`.
- **`/review` and `/security-review`.** Run the read-only review council on your uncommitted changes, a branch
  (`/review main`), a range (`/review HEAD~3..HEAD`) or a path, with an optional `-- focus` note and `--bg` to
  run as a background job. The security variant adds a security checklist. Not a git repository, nothing to
  review, an unknown target or a very large diff (sent truncated, reviewers read the rest) each get a clear
  message; the transcript keeps a one-line label instead of the whole diff.
- **`!command` passthrough and `/vim`.** `!git status` or `!pytest -q` runs a command in the workspace through
  the same permission checks as the model's `execute_command` (typing it approves ordinary commands; high-risk
  ones still ask, blocked ones are refused), shows the output, and shares it with the model on the next
  message. `/vim [on|off]` switches the prompt to vi key bindings and remembers the choice.
- **Live task checklist.** Models with tool support keep a checklist with the new `todo_write` tool for work
  with three or more steps; it renders under the tool card (☐ pending, ◐ in progress, ☒ done) and `/todos` shows
  it again. It changes nothing on disk, so it runs in every mode including PLAN, and it is cleared with the
  conversation (`/new`, `/fork`, resuming a session).
- **`/compact [focus]` and auto-compaction.** Older messages are folded into one summary while the latest turns
  stay verbatim. When the conversation passes 80% of the model's context window, Velune compacts it before the
  next turn and says so. With no model, or if the summary call fails or times out, a local digest of the
  requests and tool activity is used; an interrupted compaction leaves the conversation unchanged.
- **Project instructions (`VELUNE.md`).** Velune reads `VELUNE.md`, `AGENTS.md` and `CLAUDE.md` from the project
  root, plus `~/.velune/VELUNE.md`, and sends them with every chat turn, `/council` run and `velune ask`/`run`.
  `/init` drafts a `VELUNE.md` from the project (no model needed), `velune init` creates one when none exists,
  `# <note>` at the prompt appends a note, and `/context` shows which files are loaded. Missing, unreadable or
  oversized files never break a turn: they are skipped or capped.
- **Subcommands are discoverable in the command palette.** Type `/connect ` to list its options (`ollama`,
  `lmstudio`, `llamacpp`, `openai-compat`, cloud provider), or search by intent (`/ollama`, `/drive`, `/gguf`,
  `/resume`) to land on rows like `/connect ollama`. Commands with subcommands are marked `▸`; `/session`,
  `/mcp`, `/resource`, `/index`, `/project`, `/plugin`, `/mode` and others gained the same rows.
- After you choose a model store on another drive, Velune offers to start `ollama serve` on it, and stops only that
  process when you quit. It never stops an Ollama it did not start.

### Changed

- **`/connect` is now the one place to find, locate and connect models.** Pick Ollama, LM Studio, llama.cpp or an
  OpenAI-compatible server from the same list as the cloud providers; `/connect ollama <path>` goes straight to a
  folder. The `/model` subcommands `discover`, `connect`, `locate`, `locations`, `register`, `recheck` and `relocate`
  are gone (typing one explains where it went); `/model` only switches, lists, inspects and removes.
- The folder browser opens on the list of drives (with each drive's name and free space) instead of inside your home
  folder, so a model store on an external SSD is one step away. A drive that does not answer is left out instead of
  freezing the picker, and a folder that holds an Ollama store in a `models` subfolder is marked.

### Fixed

- Ollama models on an external drive can now be connected from inside Velune; before, they were listed as "found on disk
  but not being served" with no way to serve them.
- `/model use <id>` looks once more for a model that is not catalogued yet instead of failing on a fresh launch.

## [0.9.11] - 2026-11-30

### Added

- **A council built for each task.** `/council` now picks a *skill* (coding,
  planning, review, research) and a *permission profile* (from answer-only to edit-workspace),
  and creates a small team of agents for the task. Agents work in stages, at the same time where
  they can, each with only the tools its profile allows; writes still go through your approval,
  and one `/rewind` undoes the whole run. `/council --skill <name> --permission <name>`,
  `/council show [run]` and `/skills` (lists skills and profiles). Add your own in
  `~/.velune/skills/` and `~/.velune/permissions/`. Limits live in a new `[swarm]` section.
  `velune ask` (read-only), `velune run` and the MCP council tool use it too.
- A council run reports what it left behind: the files its tool calls really changed (also
  `files_changed` in `velune ask --json` and the MCP result), a warning when a run meant to
  change files changed none, and a diagram saved as `diagram.mmd` in the run folder. A profile
  that writes files never also offers a diff to apply, plan mode proposes changes instead, and
  when a skill has no writing role its lead writes.
- With the `integrations` profile, `/council` agents are now offered Velune's integration
  tools: every agent can read through them, and only the lead can change things. Headless
  runs say that integrations are not available.
- A council role can have its own model: `[swarm.models]` in `velune.toml`, or
  `/council models [set <role|lead> <provider/model> | clear <role|--all>]`. All models share
  the run's budget, local model servers still run one agent at a time, and an unavailable model
  is reported in the plan and replaced by the chat model.

### Removed

- `/sandbox docker`, which started a Docker container that was never stopped. `/sandbox` still
  shows the active runner; set `execution.docker_sandbox = true` to run commands in Docker.
- The `[providers] fallback_providers` setting (nothing read it) and the `VELUNE_LOG_FORMAT`
  variable (it had no effect). An old `velune.toml` that still sets `fallback_providers` loads
  as before.
- **Slash commands that repeated another command.** Use the command in brackets instead:
  `/approve` (`/manual`, `/plan`, `/auto`), `/fast`, `/max` and `/normal` (`/mode fast|max|normal`),
  `/run` (`/council`; `/run --bg` is now `/council --bg`), `/undo` (`/rewind`, or
  `git reset --soft HEAD~1` after an auto-commit) and `/hunk`, along with the
  `[execution] hunk_review_default` setting. 56 commands are now 43.
- **Slash commands that did not work.** `/settings` (`/setup`): 19 of its 22 rows saved keys
  that Velune never reads; use `/config`, `/theme` and `/crashreports`. `/lint`, `/refactor` and
  `/types`, with the checks they ran on files named with `@`; `/types` wrote files without
  asking. `/bench`, which started paid probes of every model without asking
  (`velune models benchmark` is unchanged). `/graph`, which only printed four counts.
- Modules nothing imported: the old display theme, git and config context helpers, the model
  scorer and profiler with the provider benchmarker, the error loop detector and the
  `velune.cli.main` shim.

- **The fixed five-seat council** (Planner, Coder, Reviewer, Challenger, Synthesizer, the critics,
  arbitration, tiers and debate), replaced by the council above. With it go `/roles` (`/cm`),
  `velune models assign`, the council tier and critic settings of `/fast` and `/max`, and
  `--council-tier` on `velune ask` (still accepted, with no effect). The settings
  `[cognition] max_council_tier` and `default_tier_override` and
  `[providers] allow_cloud_fallback_from_local` are gone; config files that still contain them
  load as before.

- Code that nothing ran: the prompt-intelligence package, the unused agent classes, the task-plan
  executor with its rollback and validation steps, the provider router, the graph memory tier,
  the unwired MCP HTTP listener, the unused `comment_issue` tool and unused telemetry helpers.
- Settings that had no effect: `[memory]` (all keys), `[context] compression_threshold` and
  `priority_tiers`, `[execution] sandbox_enabled`, `auto_snapshot`, `require_confirmation` and
  `dry_run_default`, and `[telemetry] export_otlp`. Config files that still contain them load as
  before.
- The "Git snapshot and rollback for plan-driven changes" entry in `SECURITY.md`. That code was
  never reached. `/rewind` is unaffected.
- **`velune native`** and the experimental native orchestration engine, together with the
  unused second ("deliberative") council engine. Chat, `/council`, `ask` and `run` never
  used them. The settings `[orchestration] engine` and `[cognition] council_engine` are gone;
  config files that still contain them load as before.

### Changed

- **`velune chat` opens the normal REPL**, with its tools and slash commands, instead of a
  separate chat loop that had neither. `velune chat --session <id>` and `velune session resume`
  open it with that session loaded, and `--plain` works as it does for `velune`.
- The home screen's "no providers configured" hint points to `/connect`.
- Documentation corrected against the code; `docs/integrations.md` merged into
  `docs/development.md`. The docs now state that chat can fall back to another configured
  provider (including a cloud one) when the active provider fails.

### Fixed

- After a plain `pip install` whose Scripts folder is not on `PATH`, `python -m velune --version`
  now says so and shows the command that fixes it. The docs explain why `where velune` prints
  nothing in PowerShell.
- **`/dashboard` no longer breaks the screen.** It used a live view that showed nothing in the
  full-screen REPL, then dumped a terminal-high block into the transcript, and read the keyboard
  from a second thread that could swallow your next line. It now prints the dashboard once and
  returns to the prompt; run it again to refresh.
- `/skills` keeps skill and profile names whole in narrow terminals, and `/skill` works as an
  alias.
- **Pickers no longer break the REPL screen.** The `/project` and `/session` pickers and the
  tool-approval prompts opened a second terminal app on top of the REPL: it drew over the
  transcript and, when closed, left a stale frame with no status bar. Every picker now opens in
  the REPL's own palette, which also fits in narrower panes (down to about 50 columns). The
  `/model locate` folder browser does too: each folder is a palette step, and `.. (up)` goes up.
- `/project status` no longer fails when a background job exists, and drops its empty
  "Key / Value" header. `/project list` shows each path on its own line instead of cutting it off.
- `/dashboard` lists only the providers in use and counts the unconfigured ones in one line.
- **Chat no longer sends a local-model prompt to a cloud provider.** When a chat turn on a local
  model failed, the REPL could retry it on any configured provider, including a cloud one. It now
  only falls back to other local models; a turn on a cloud model may still use any provider.
- `velune.toml` is checked at startup again. An unknown `default_provider` or a missing
  `workspace.root` is logged as a warning; Velune still starts. The check no longer requires an
  API key in an environment variable, since keys are normally kept in Velune's keystore.
- The hint after a council run pointed at `velune trace --run <id>`, which does not exist; it now
  says `velune logs --run <id>`.
- `[mcp] allowed_hosts` was ignored by the REPL, so `/mcp connect` and auto-connect could reach
  hosts outside the allowlist.
- A `[mcp.servers.<name>]` table in `velune.toml` made Velune discard the whole file and use
  default settings.
- `/session save` and `/session export` wrote a new session file on every call. They now update
  the session's own file.
- `/new` kept the old session id and the last turn's file journal, so `/rewind` could undo a
  change from the previous conversation. `/new` and `/fork` now archive under the old id, clear
  its autosave (the next launch no longer reports a crash) and start a new id.
- `/recover` listed the session that was still running, and `--all` promoted it.
- `/mode fast` and `/mode max` changed the model without saving it as the default.
- The REPL's `/doctor` ran a shorter, out-of-date list of checks. It now runs the same checks as
  `velune doctor`, except memory health (shown by `/memory`).
- `/session resume` hid errors when loading a saved session, and `/session summary` did not find
  the ids that `/session list` shows.
- `/stats` showed a fixed "Approval mode" instead of the execution mode; `/context` said `/clear`
  resets the conversation (it is `/new`); `/diff` claimed to show only council changes.
- **`/council` failed with "every model call failed or timed out" before calling a model.** The
  security filter read `retrieval(10)` in the repository summary as a call to `eval`, and a
  match rejected the whole request. It now matches only a real `eval(`, and repository text is
  marked as data instead of ever stopping a run.
- **pip installs: "velune is not recognized" after the "Scripts ... not on PATH" warning.**
  `python -m velune doctor --fix` now adds the Scripts directory to the Windows *user* PATH
  (never the machine PATH) instead of only printing a PowerShell command. Open a new terminal
  afterwards. On other platforms it prints the shell-profile line.

## [0.9.10] - 2026-11-18

### Added

- **Ask-first automatic updates.** Once a day an interactive session checks PyPI for a newer
  release and asks once per version whether to install it. An accepted update runs after you
  quit, from a detached helper that waits until every Velune process has exited, then updates
  (uv tool, or pip `--user` / venv), verifies `velune --version`, and repairs a uv tool once if
  needed. The next start reports the result. `[update] auto = "ask" | "notify" | "off"`,
  `VELUNE_NO_UPDATE_CHECK=1`. On Windows, `velune update` now schedules the same post-exit
  update instead of refusing.

### Fixed

- **Velune could vanish or break after re-installing or upgrading it.** Replacing a running
  installation on Windows fails part-way (Windows keeps its files locked), leaving a
  half-deleted environment. `install.ps1` / `install.sh` now refuse while Velune is running
  from the installation (`VELUNE_STOP_RUNNING=1` stops it instead), and repair once if the new
  install does not start. `velune doctor` detects a damaged installation (files not matching
  the package RECORD, or pip's leftover `~elune*` folders) and prints the repair command.

- **`/council` could freeze the terminal at the file-approval prompt.** The accept/reject prompt
  was a blocking `input()` inside the running full-screen app (frozen loop, two readers on one
  terminal, no timeout), and its `[a]`/`[r]` labels were eaten as Rich markup. It now uses the
  REPL's own widgets, never blocks, and rejects on timeout, cancel or no terminal.
- **Council runs can no longer hang before they start or after they fail.** Repository-context
  gathering has its own 30 s limit (`VELUNE_COUNCIL_CONTEXT_SECONDS`), the stream's end signal is
  sent on every exit path, and the context steps run off the event loop (git and config lookups
  concurrently).
- **Rate limits (HTTP 429) are bounded.** A provider's `Retry-After` is honoured up to 20 s and a
  longer wait fails fast; a call backing off no longer holds one of the provider's request slots.
- **Less CPU while working.** The council's streaming panel redraws at most every 80 ms instead of
  per token; the spinner and streamed-text refresh slow down when the terminal is slow to repaint;
  repository and Ollama polling back off while idle; startup model probes run at most 4 at a time.
  New "Performance and background work" section in `docs/reference.md`.
- **`pip install --user` installs are now recognised.** `velune update --check` no longer says
  "Ownership could not be confirmed" for a pip user install: ownership detection now identifies
  `pip --user` (`pip_user`) and pip-in-a-venv (`pip_venv`) installs and shows the exact
  `python -m pip install --upgrade [--user] velune-cli` for the running interpreter. Velune still
  never changes a pip install itself, and `update` refuses anything it cannot prove it owns.
- **`velune doctor` explains a missing Scripts directory.** When the `velune` launcher was
  generated but its directory (for example `%APPDATA%\Python\PythonXY\Scripts`) is not on PATH,
  doctor says the install succeeded, names the directory (from `sysconfig`, not a hardcoded
  version) and prints a copy-paste fix. It never edits PATH.

## [0.9.9] - 2026-11-17

### Added

- **Database integrations on the integration runtime** (PostgreSQL, MySQL / MariaDB, Supabase;
  `pip install "velune-cli[postgres]"` / `"velune-cli[mysql]"`). The agent can list connections, inspect
  databases, schemas, tables, views, columns, primary and foreign keys, indexes, constraints and table
  relationships (bounded, paged, filtered by the connected role's own privileges), run read-only queries, make
  approved changes, and group statements in explicit transactions, discovered with `integrations_list` /
  `integrations_enable` in the categories `connections`, `schema`, `query_read`, `query_write` and
  `transactions`. See [Databases](docs/integrations/databases.md) and [Development](docs/project/development.md).
  - **Named connections.** One integration serves any number of connections (`connection="staging"`);
    `/resource configure postgres staging --env staging --read-only` stores the endpoint and password together in the encrypted keystore, and
    `[resources.postgres.connections.<name>]` only names a credential and sets policy (`read_only`, `environment`,
    limits, column redaction), so a repository cannot redirect a stored password. A non-local host needs a stored
    opt-in and TLS.
  - **Safe SQL.** Values are bound parameters, never spliced in; exactly one statement per call; the text is
    tokenized and classified structurally (data-modifying CTEs, `EXPLAIN ANALYZE`, `SELECT ... INTO`, row locks and
    side-effect functions are not reads); reads run in an engine-enforced `READ ONLY` transaction; administrative
    statements are blocked in every mode; results are bounded, JSON-safe and column-redacted; statements time out
    and are cancelled.
  - **Transactions.** `transaction_begin` / `_execute` / `_commit` / `_rollback`, each statement authorized on its
    own; a failed statement can never be committed; idle or lost transactions roll back; disconnect never leaves one
    open.
  - **Diagnosis.** `health` and `diagnose` walk driver, configuration, TLS policy, reachability, login and a test
    query and report where a connection stops; driver errors are normalized with hints and never echo credentials or
    row values.
  - **Supabase.** Reads use the anon key so Row Level Security applies; bounded, redacted rows with filters, order
    and paging; several named projects. The service-role key is never shown to the model and using it asks in every
    mode.
- **Authenticated Docker ownership ledger** and **structural Compose scan** (security follow-up to the Docker
  integration). Ownership records carry an HMAC-SHA256 whose key lives in the encrypted keystore; a forged, edited,
  copied, old-format or corrupt record file is set aside and nothing in it is trusted. Writes are atomic, fsynced,
  locked across processes and merged. The Compose scan now parses the file (PyYAML `safe_load`, with limits) in
  addition to the line scan, so flow-style YAML, quoted keys, anchors, JSON files and variable bind sources are
  seen; what cannot be inspected is reported as unverified. `pyyaml` joins the `docker` extra.
- `postgres` and `mysql` extras for the database drivers.
- **Native Docker Engine integration** (Docker SDK for Python, `pip install "velune-cli[docker]"`). The `docker`
  integration now covers containers (create, start, stop, restart, pause, unpause, remove, logs, health, stats,
  readiness), images (list, inspect, pull, tag, remove), volumes, networks and Compose (inspect, up, stop, down,
  ps, logs) in 36 operations, with bounded, redacted output and environment variables shown by name only. See
  [Docker](docs/integrations/docker.md).
  - **Proven ownership.** Objects Velune creates are recorded by their stable id and a creation fingerprint in
    Velune's data directory (surviving restarts, reconciled against the daemon); labels are only claims, a
    pre-existing image tag or a reused name is never adopted, and Compose adopts only the resources it newly
    created. In Auto mode the agent manages only what it created; existing containers, images, volumes and
    networks in use need approval.
  - **Connection.** Windows named pipe, Linux/macOS sockets, `DOCKER_HOST`, docker contexts, `ssh://`, and `tcp://`
    only with TLS and a client certificate; unauthenticated network sockets are refused. Availability means the
    daemon answered, not that the CLI exists. Reads reconnect after a daemon restart; changes are never retried.
  - **Escalation.** Privileged mode, capabilities, host networking, devices, non-loopback ports, Docker-socket and
    secret bind mounts, external Compose volumes/networks and remote daemons each need a person; a bind mount
    outside the workspace is refused in Auto mode.
- **HTTP and API integration.** The agent can send HTTP requests (GET, POST, PUT, PATCH, DELETE, HEAD,
  OPTIONS), inspect structured, redacted responses, check them with deterministic local assertions,
  diagnose a failing API, run API collections and explore OpenAPI 3.x specifications — through the same
  integration runtime as Docker and the databases (`http__request`, `http__collection_run`,
  `http__openapi_call`, … discovered with `integrations_list` / `integrations_enable`). No Postman
  application or cloud service is involved. See [HTTP](docs/integrations/http.md).
  - **Environments and variables.** `[resources.http.environments.<name>]` with a base URL, `{{variables}}`
    and secret variables that hold credential *references*; unknown variables are errors, and a secret may
    only be sent to its own environment's origin.
  - **Credentials** (bearer, basic, API key in a header or query, OAuth2 client credentials) live in the
    existing encrypted keystore (`/resource configure http <reference>`) and are **bound to one origin**:
    never sent to another host, port or scheme, nor after a redirect.
  - **Collections** (`.velune/api/collections/*.json`, format `velune-api-collection/1`) with ordered
    requests, assertions and value extraction between requests; import/export of a *subset* of Postman
    Collection v2.1 (no scripts, tests, auth or environments). A collection run is authorized against every
    request in it at once and cannot be a way around approval.
  - **OpenAPI** 3.0/3.1 specs from a workspace file or URL (YAML with the new `velune-cli[api]` extra) are
    searched rather than turned into tools; calls are checked against the spec before they are sent.
  - **Network policy.** Cloud-metadata and link-local addresses are never reachable; private ranges need a
    trusted origin; `localhost` works for development; unusual IP notations and URL tricks are rejected;
    redirects are re-validated hop by hop and drop credentials when the origin changes; connect/read/write
    timeouts, an overall deadline, request and streamed response size caps, bounded decompression and a
    redirect cap apply to every request.
  - **Permissions.** Reads run; Manual asks for a change; Plan refuses one; Auto still asks for a DELETE,
    for production environments, for changes to an untrusted remote origin and for sensitive local service
    ports. A `GET` whose path looks state-changing is treated as a write.
- **`edit_file` tool: targeted edits instead of whole-file rewrites.** The agent replaces an exact
  string that must match one place (or every place, with `replace_all`). Ambiguous or missing
  matches are refused with line numbers or the closest line, so the model can correct the call.
  It works on files larger than what `read_file` shows in one call.
- **Every file change returns a verified diff to the model.** Writes, edits, creations, deletions
  and moves report `+added -removed`, a unified diff and the new content hash, and are checked on
  disk afterwards; a change that did not land is reported as an error, not a success.
- **`/rewind`** undoes the file changes from the agent's last turn (or the last Council edit set).
  Files changed again since the turn are skipped and reported, never overwritten.
- [File changes](docs/safety-and-data/file-changes.md) documents every tool, the safety model, provider
  support, and how to add a tool.
- **Integration permission scopes.** Operations on an application (a container, a database, an MCP
  server) are now described to the permission system as dedicated `INTEGRATION_READ`, `_WRITE`,
  `_EXECUTE` and `_DELETE` actions carrying a dotted scope such as `docker.container.start`,
  `database.query.write` or `mcp.<server>.<tool>`. An integration action without a valid scope is
  refused in every mode. See [Development guide](docs/project/development.md).
- **Resource ownership.** A per-session ledger records which resources this task created. Anything
  else, including containers that already existed, is never assumed to be the task's own: starting,
  stopping or restarting it is high-risk and asks in every mode, Auto included.
- **Compose files decide how risky `compose up` is.** The compose file is inspected; a privileged
  container, host network or namespaces, a host bind mount, the Docker socket, a device, or an
  `include`/`extends` it cannot inspect needs explicit approval and is never started unattended.
- **Background process supervision.** A background command now records its process id, keeps a
  bounded live log, and can be waited on (`wait_until_ready`: a log pattern and/or a loopback port),
  stopped with its whole process tree (`terminate_job`) and cleaned up at exit. A background job runs
  until stopped instead of being killed after 30 seconds, and a Ctrl+C on a foreground command no
  longer kills it.
- **Secret redaction for integrations.** Credentials loaded for a connector are registered and masked
  wherever they appear; URL passwords, `password=` / `api_key=` pairs and values under sensitive keys
  (`Authorization`, `Set-Cookie`, `token`, …) are masked in structured results.
- Resource results are structured: normalized error codes (`connection_failed`,
  `authorization_denied`, `timeout`, …), the integration, resource ids, duration and warnings.
- `/resource info <id>` shows each action's permission scope.
- **The agent can discover and use integrations.** It starts with two discovery tools
  (`integrations_list`, `integrations_enable`) instead of every operation, enables what a task needs, and
  gets those tools on its next turn (`<integration>__<operation>`, e.g. `docker__stop`). Enabling grants no
  permission: every call is validated and authorized by the same gate as a direct call. Integrations report
  whether they are usable (`connected`, `available`, `unavailable`, `needs_configuration`); the Docker
  integration needs a running daemon, not just the CLI. At most `resources.max_exposed_tools` (default 24)
  operation tools are shown at once; the rest stay reachable through an `integration_call` dispatcher that is
  authorized as the operation it stands for. `resources.expose_to_model = false` turns it all off. See the
  [development guide](docs/project/development.md).
- **A `process` integration** lets the agent read the status and logs of, wait for readiness of, and stop the
  background commands it started, by job id only (never a process id).
- The tool loop can rebuild the tools it offers between model turns (a `DynamicToolSource`); native and MCP tools
  are unchanged.

### Changed

- **Database integrations.** `query` is now read-only: a statement that changes data is refused with a pointer to the
  new `execute` operation (which asks); previously `query` ran writes after approval. Every database change
  (`INSERT`/`UPDATE`/`DELETE`, DDL, transaction commit) is high-risk, so Auto mode asks for it (it previously ran
  ordinary writes unattended), and `explain` can no longer be used to run a write (`EXPLAIN ANALYZE`).
  `describe_table`, `list_tables` and `list_databases` return structured, paged results that respect the role's
  privileges. Supabase `query` returns `{rows, rowcount, truncated, role}` instead of a bare list, and service-role
  use is high-risk and always asks.
- The Docker ownership record file format changed (authenticated). An existing unauthenticated file is set aside and
  its records are not trusted, so objects Velune created before the upgrade are treated as pre-existing.
- **The Docker integration moved from a CLI wrapper to the Docker SDK.** `ps`, `inspect`, `logs`, `start`, `stop`
  and `restart` keep their names; container ownership is now by id rather than name; Compose commands carry a
  forced project name. Docker now has 36 operations, so enable them by category rather than all at once.
- **Resource actions and external MCP tool calls are authorized by the same permission gate as every
  other tool.** They follow your execution mode, "always allow" grants and the audit trail
  (`velune trace --type permission`) instead of a separate approver. In Plan mode they are refused
  (an MCP call previously only asked); in Manual they ask; in Auto ordinary changes run, while
  destructive operations and anything this task did not create still ask. An MCP tool that declares
  itself destructive always needs a person; a `readOnlyHint` is never trusted to lower the risk.

### Fixed

- **Git tools act on the opened workspace.** `git_status`, `git_diff`, `git_log`, `git_blame`, `git_branch`,
  `git_commit` and `git_checkout` resolved their `directory` against the process working directory instead of the
  workspace, so `velune --workspace <path>` started from another folder made every one of them fail, and a start
  from a subfolder returned empty blame and diff results. Relative paths are now anchored to the workspace, as
  the file tools already did; a directory outside the workspace is still refused.
- **`git_status` reports the right file names.** The first character of the first path was cut off when the first
  change was unstaged (`app.py` was reported as `pp.py`), a rename was reported as `old -> new`, and a git failure
  was reported as a clean tree. Paths are now exact, a rename is listed under its new name, and a failure is an
  error.
- **GitHub provider:** a `403` answered with a non-JSON body (a proxy or WAF page) is reported as an
  authentication error instead of crashing with a JSON decode error.

- **DNS rebinding in `web_fetch`.** The URL was validated against one DNS answer and then fetched with a second,
  independent lookup, so a hostile DNS server could answer with a public address first and an internal one
  second. The name is now resolved once, the answer validated, and the connection made to exactly those
  addresses (TLS still verifies the real host name). Behind an `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY`
  the proxy resolves names itself, so only the existing URL validation applies there.
- **A call retried after its tool appeared is no longer refused as "already failed".** When the set of tools
  offered to the model changes, the loop forgets which calls failed because their tool did not exist yet.
- **Gemini: a function with no parameters is declared without a `parameters` schema** instead of an empty
  OBJECT schema, which Gemini is known to reject (one rejected tool fails the whole request). Functions that take
  parameters are unchanged.
- **Line endings are no longer rewritten on Windows.** Writes used `Path.write_text`, which turned
  every LF line ending into CRLF, so changing one line of an LF file rewrote every line. Existing files now
  keep their encoding, byte-order mark and line-ending style (LF, CRLF or mixed); new files are
  written exactly as given.
- **Writes are atomic.** File content is written to a temporary file and swapped in, so an error
  can no longer leave a half-written file. `move_path` with `overwrite` no longer deletes the
  destination before moving.
- **A file you edit while the agent works is not overwritten.** A write or edit to a file that
  changed on disk since the agent read it is refused as a conflict, and the agent re-reads it. The
  tool loop now lets the agent retry such a call after re-reading the file.
- **LM Studio can use tools.** It advertised function calling but never sent the tool definitions
  or read tool calls, so the agent could not act; tools and streamed tool calls now work (tested
  against a mocked server).
- `create_file` fails on an existing file instead of silently doing nothing, and the approval
  preview no longer labels a new empty file as a deletion.

### Security

- **Commits no longer pick up credential files unasked.** `git_commit` stages every change by default; if that
  includes a file Velune treats as a secret (`.env`, a private key, `.npmrc`, `.git-credentials`, ...) that no
  ignore rule excludes, the commit now needs your confirmation in every mode, the prompt names the files, and an
  "always allow" grant does not cover it. `git add` / `git commit -a` run through `execute_command` are judged
  the same way.
- **Git settings that run a program need approval in every mode.** `git -c core.fsmonitor=...`,
  `-c core.sshCommand=...`, `git config core.hooksPath ...`, a credential helper, an alias, a remote URL rewrite and
  similar settings make git start a program that is not on the executable allowlist; in Auto mode they ran without
  a prompt. They are now high-risk, as is any `git config --global` / `--system` / `--file` write. Reading a
  setting and ordinary settings (`user.name`, `core.autocrlf`) are unaffected.
- **Search no longer prints credential files that `read_file` asks about.** `grep_files` and `find_files` hid
  `.env`, `*.key`, `*.pem` and `secrets.json` but not SSH private keys (`id_rsa*`, `id_ed25519*`, `id_ecdsa*`),
  `.npmrc`, `.pypirc`, `.netrc`, `.git-credentials` or the `.ssh/`, `.aws/` and `.gnupg/` folders. They are hidden
  now, a test keeps the two lists in step, and `.git-credentials` is a secret file for `read_file` and writes too.
- **`git grep --no-index` / `--untracked` asks first**, because it reads files git ignores, credential files
  included.
- `/push` refuses a remote name that begins with `-`, so it cannot be read by git as an option.
- **Documentation:** SECURITY.md now states that the command runner removes code-injection variables only, not
  secrets: API keys exported in the shell that started Velune are visible to a program the agent runs.

- **HTTP requests cannot reach cloud-metadata or link-local addresses, and a public hostname cannot be used
  to reach loopback or a private network** (resolved addresses are validated and connected to as IP
  literals). Project configuration cannot add trusted origins unless the workspace is trusted, and an
  `httpx` log line can no longer carry an API key from a URL.
- **Changing `.git/`, `.velune/hooks.json` or `velune.toml` always asks first**, in Auto mode too,
  and is never covered by "always allow": these files can make git or Velune run commands.
- The workspace boundary is re-checked right before a file is replaced, and the Council's edit
  applier now refuses paths outside the workspace on its own instead of relying only on the caller.

- **Windows: a program planted in the current directory is no longer run by bare name.** Velune runs
  `git` and other tools without a path, and Windows searched the current directory first, so a
  `git.exe` committed to a repository you cloned and opened Velune in would run. Velune now disables
  that search for its process (`NoDefaultCurrentDirectoryInExePath`). Confirmed on Python 3.11, 3.14
  and 3.15.
- **Credential files are private from creation.** The encrypted credential store and the persisted
  master-passphrase file were written with the default permissions and restricted afterwards; they are
  now created `0600` / ACL-restricted before any data is written, never through a stale file or
  symlink, and `icacls` runs from the system directory.
- **Restoring a backup no longer follows links inside the archive** on Python versions without the tar
  `data` filter, and a `TypeError` during extraction is no longer retried without the filter.
- The SQL identifier check for the Postgres connector is a full match (a trailing newline was accepted).
- **CI/CD:** every action is pinned to a commit SHA; the release workflow's token is read-only except
  for the two jobs that need more, it no longer uses a pip cache, and the gitleaks download is
  checksum-verified. Dependabot waits seven days before proposing a new release. See
  [SECURITY.md](SECURITY.md#supply-chain-ci-and-releases) for the remaining accepted risks.

---
- **Integration tool arguments are validated strictly** (unknown names, wrong types, enum and range
  violations) before anything runs, and a connector redefined after its tools were offered is refused.
- **Docker names are never parsed as options.** A container, image, path or tag starting with `-`
  (`--help`, `-a`) is rejected before `docker` runs; read actions run without asking, so this was
  reachable without a prompt.
- **Stopping a background job can no longer signal an unrelated process.** The job's process
  creation time is recorded and checked, and a job that has already finished is left untouched,
  because operating systems reuse process ids.
- **Integration credentials are masked wherever they could surface.** Secrets resolved for a
  connector are registered with the redaction layer, so they are scrubbed from resource results,
  errors and approval previews, and from any tool output that echoes them.


### Added

- **Native orchestration engine (experimental, opt-in, off by default).** `velune native "<task>"
  --provider <id> --model <id>` runs a task on the new engine; it never runs unless you enable it
  (`VELUNE_ORCHESTRATION__ENGINE=on`, or `[orchestration] engine = "on"` in `velune.toml`; a value in
  `velune.toml` wins over the environment variable) and never falls back to normal chat, the Council,
  another provider or another model. `chat`, `ask`, `run` and the Council are unchanged.
  - **One read-only agent (default).** It may call a single tool, `read_file`. Every call is shown to
    you and runs only after an explicit yes; the approval covers that one call and is never remembered.
    `--yes` does not approve, and there is no approval without an interactive terminal.
  - **`--plan-review` (opt-in).** A plan, an execution step (the only one that may read files) and a
    review, with at most one revision. One provider and model do all three, so the review is a second
    pass by the same model, not an independent check; the output says so.
  - **One time limit and one request budget** (`--timeout`, default 120 s) cover every step, including
    retries. Ctrl-C, a time limit, an exhausted budget and a refused tool call each end the run with a
    distinct message; nothing further is requested afterwards. Errors are fixed messages with no raw
    provider text, and credentials are scrubbed from everything sent to or returned from the model.
  - Documented in `docs/native-engine.md` (removed together with the engine after 0.9.10).

### Added

- **Local-model recovery.** Local models you activate or register are remembered in
  `~/.velune/local_models.json` (endpoint, storage path, last known metadata, availability, last
  failure) and are never dropped because a drive or server is unavailable. They stay listed as
  unavailable with the reason (storage path missing, server unreachable, timeout, model missing,
  not served) and a next step; a message sent to an unavailable model is not sent and stays in the
  composer. Reconnecting the same drive restores the model with no setup.
  - New `/model recheck [id]`, `/model relocate <id> <path>` and `/model register <path>`
    (Ollama store in place; `.gguf` file or safetensors folder imported into Ollama after a
    size-stating confirmation, then verified).
- **Key source reporting.** `/model status` and `velune provider test` show whether the saved key or
  an environment variable is in use. `NGC_API_KEY` is accepted for NVIDIA.
- `VELUNE_PREFER_ENV_KEYS=1` makes environment variables take precedence over saved keys.

- **Execution modes: Manual, Plan and Auto** (`/manual`, `/plan`, `/auto`,
  Shift+Tab, `velune --mode`, `[execution] mode`; the status bar shows the mode).
  - **Manual** (default) reads freely and asks before every change. Related
    changes are approved together.
  - **Plan** writes a plan to `.velune/plans/<name>.md` (objective, findings,
    changes, files affected, risks, rollback, order) and changes nothing. You can
    revise it repeatedly; only an explicit approval executes it. Changes outside
    the plan's files ask first, and the results are written back into the plan.
  - **Auto** edits, creates, deletes and runs commands inside the project without
    asking, and iterates until tests pass.
  - **In every mode**, these always need confirmation: anything outside the
    project, high-risk operations (`git reset --hard`, `git clean`, force-push,
    recursive deletes, global installs, system changes), and secrets.
  - Enforced at the tool layer; every decision is recorded (`velune trace --type permission`).
- **Execution modes hardened.**
  - **Plan approval can't be bypassed by switching modes.** Leaving Plan mode pauses
    a running plan (it needs a fresh approval to continue), a plan the model wrote
    is always treated as unapproved whatever its Status line says, and a stale
    "executing" plan can no longer unlock writes during the next planning turn.
  - **Auto has a strict workspace boundary.** It refuses any change outside the
    project (previously it asked), including commands whose arguments name a path
    outside it (`../x`, absolute paths). Locations granted in Manual don't carry
    into Auto. High-risk operations and secrets still ask.
  - **Pending plan state is explicit.** The status bar shows `⏸ PLAN · awaiting
    approval`, `⏸ PLAN · executing`, or `· plan pending` in the other modes; the
    plan summary ends with "Waiting for approval."; all three modes have a badge
    glyph; Shift+Tab briefly confirms the new mode in the status bar.
- **Folder tools:** `create_directory`, `delete_directory`, `move_path`. These are
  native Python, so they work on Windows, where `mkdir` through the command tool
  could not.
- **Math in responses is rendered in the terminal.** LaTeX that models write (`$x^2$`, `\( … \)`,
  `$$ … $$`, `\[ … \]`, `\begin{bmatrix} … \end{bmatrix}`) now shows as readable Unicode:
  - matrices of any size with tall brackets and aligned columns;
  - stacked fractions, roots, and sums or limits with their bounds;
  - sub- and superscripts, Greek letters and operators.

  Inline math, including math inside table cells, renders on one line. A formula still streaming in
  is laid out as it arrives, instead of flashing raw source.

  Consoles that can't show Unicode get an ASCII version. A formula too wide for the terminal falls
  back to one line, and one Velune can't parse is shown as written. Code blocks and inline code are
  never touched. No new dependencies; turn it off with `[display] math_rendering = false`.

### Fixed

- **`read_directory`, `find_files` and `grep_files` now agree on what is ignored.** They used three
  different rule sets: `find_files` and `read_directory` honoured only the root `.veluneignore`, so
  they listed files that `grep_files` hid, and nested `.gitignore` files only worked through a `git`
  subprocess. All three now share one matcher that follows Git's rules: a `.gitignore` and a
  `.veluneignore` in every directory apply to it and its descendants, deeper files override
  shallower ones, `!` negation works, and nothing inside an excluded directory can be re-included.
  It needs no `git`, re-reads edited ignore files on the next call, never enters excluded
  directories, and agrees with `git check-ignore` on thousands of randomly generated trees.
  - **Shared defaults** (each documented with its reason in `DEFAULT_IGNORE_RULES`): VCS data,
    secrets, dependency trees, caches and build output, binary media/archives/databases, editor
    litter, `.velune/`, and vendored code (`vendor/`, `third_party/`). `find_files` and
    `read_directory` now hide the vendored directories and `.velune/` as `grep_files` always did.
    Files that are merely awkward to search (`*.parquet`, `*.min.js`, `*.min.css`) and SVG
    (`*.svg`, which is text and often source) are no longer hidden by default anywhere: a repository decides, with its own ignore files.
  - **Case follows Git.** Matching uses the repository's `core.ignorecase` (or, with no repository,
    the filesystem), so `Build/` hides `build/` on Windows exactly as Git does.
  - **Nothing is dropped silently.** Patterns with many `**` or `*` are matched in bounded time, not
    skipped. A pattern Git itself cannot use (such as an unterminated `[`) and an ignore file that
    cannot be read are reported: `find_files`, `grep_files` and `read_directory` append an
    `ignore_warning` entry naming the file, line and reason, so you and the model know files that
    rule was meant to hide may appear.
  - **One link policy.** A symlink or Windows junction to a directory is never followed by any of
    the three tools, so a directory is reached by one path only, links cannot loop, and nothing
    leads out of the project (`find_files` used to follow a junction that left the project, and
    the two search tools disagreed about links inside it). A link to a file that points outside
    the project is hidden. Ignore files are never read through a symlink or from outside the project.
- **`/council` now sees your repository.** It read its services from a container the app never
  filled, so every council run started with "Repository context unavailable." and took git and
  config context from whatever directory Velune was launched in. The council, its tier
  classifier and the code tools (`semantic_code_search`, `symbol_search`, `go_to_definition`) now
  use the running app's own services, so each workspace gets its own context. No provider is
  contacted and no model is probed as a result.
- **`/council` no longer corrupts the screen.** Council agents drew their own live panels straight
  onto the terminal under the full-screen app, overwriting the transcript and the input line. Progress
  is now added to the transcript like other output.
- **Searching a large project no longer freezes Velune.** `grep_files` and `find_files` run off the
  UI thread, return at most 100 / 500 results (with a `truncated` note when cut off), skip files over
  1 MiB and binary files, stop after 10 s, and treat the pattern as a per-line regex. A slow or
  pathological pattern such as `^(a+)+$` is cut off instead of hanging, and an invalid pattern is
  reported as an error. They also resolve the directory against the project, not the launch folder.
- **Saved API keys lost across restarts.** A failed OS-keyring read no longer generates (and stores) a
  new master key over the real one. Credential saves are read-modify-write under a lock, confirmed
  by reading back, and raise on failure; an unreadable store is never overwritten (backup read in
  place, unreadable file kept aside). Another process's saved key is no longer reverted.
- **A saved key beats a stale environment variable**, so the key you verified is the key used.
- **Keys wrongly marked invalid.** A 403, timeout, rate limit, outage or Velune's own format
  pre-check no longer invalidates a key; the key is saved unverified ("Credential saved, but
  validation could not be completed") and re-checked. Invalid keys are re-checked every 6 hours.
- **NVIDIA NIM.** Models were tagged `nvidia_nim`, which nothing could route to; they now use
  `nvidia`, and older caches are migrated. Keys are confirmed with a one-token completion because
  `/v1/models` accepts any key. Embedding/rerank/image models are no longer listed as chat models,
  and errors are typed (403/404/429) with stream parsing hardened.
- **Model lists shrinking.** A refresh no longer clears the catalog first; a provider whose listing
  failed keeps its last known models, and a curated fallback is labelled with the failure reason.
  OpenAI/Anthropic discovery reads the key at scan time, follows the configured base URL, and
  Anthropic listings are paginated. Fine-tuned OpenAI models are listed; Responses-only models are not.
- Anthropic requests no longer send `top_p` alongside `temperature` (newer models reject both).
- **`OLLAMA_HOST` is honoured everywhere** (validation, liveness, `doctor`, `init`, chat), not only
  discovery.
- Onboarding no longer titles every failure "Invalid API Key", shows all discovered models rather
  than the first 30, and reports discovery failures.

- **LaTeX in answers was printed broken** (`[ A=\begin{bmatrix} 1 & 2 & 3\ 0 & …`). Markdown treated
  `\[`, `\(` and `\\` as escapes and deleted the backslashes before anything could render the math.
  The math is now taken out before Markdown parsing. `velune ask`, `velune run` and council agents
  now use the same renderer as the REPL; they used to print responses as plain text.

- **Every turn after a failed or denied tool call was rejected by Groq** ("rejected the request
  as malformed (HTTP 400)"). Velune sent an internal `is_error` field that the OpenAI-style APIs
  don't accept. It is now removed for those providers, and a 400 shows the provider's own reason.
- `/push`, `/pr`, `/issue`, council edits and the MCP server no longer bypass approval. The command
  tool's `directory` argument can no longer point outside the workspace. The Docker sandbox now
  applies the same command allowlist.
- Tool output is redacted for API keys and tokens before it reaches the model. An identical tool
  call that already failed is not retried blindly.
- **Command palette and `/` completion now match by name prefix.** Typing `/c` lists only the commands whose
  name starts with `c` (and `/co` narrows that further). Before, aliases and search keywords were matched
  loosely too, so `/co` returned 29 results led by `/index` (through its `/cog` alias) and `/m` pulled in
  `/roles` and `/pull`. Aliases and keywords still find a command when no name starts with what you typed,
  so `/anthropic` and `/login` still reach `/connect`.

- **Council runs no longer treat failures as success.** A judge (reviewer, challenger or critic) that
  timed out, errored or answered with something unparseable used to count as an approval, and a
  synthesizer timeout was shown as the answer. Such judges now abstain: they are named in the
  arbitration flags (`JUDGE_UNAVAILABLE:<seat>`, `NO_REVIEW`) and cap confidence (0.60 when one judge
  is missing; 0.40 plus a human-review request when the reviewer or half the judges are missing; 0.30
  when none ran). A synthesizer failure produces the degraded report instead of an error string, a failed
  debate revision keeps the previous proposal, a judge that cannot re-review does not confirm a
  revision, and runs that produced no answer are failures in the REPL rather than stored answers.
  Degraded results are labelled (`ask --json` reports `degraded`). The debate revision now sees the
  proposal it is revising, and the synthesizer is told the council's confidence and flags.
- **`/council` and `/mode fast|max` now force the council tier they promise.** The tier was dropped
  before it reached the orchestrator, so `/council` ("force full") classified the task like any other.
  A forced tier that a hardware or config ceiling (or low-resource mode) lowers is announced, and
  `ask --council-tier` rejects unknown names. `/council` is slow and makes many model calls.
- **`/mode fast` now really skips the critics.** "Critics: disabled" was only printed. The Challenger
  and the four specialised critics are skipped (the Reviewer stays), including for `/council`.
- **A council seat whose provider fails can fall back to another model.** The mechanism existed but was
  never given any providers, and it was skipped on timeouts. Fallbacks follow
  `providers.fallback_providers` in order and are announced as `[Fallback]`. Because a prompt can
  contain your code, a local model never falls back to a cloud model unless you set
  `providers.allow_cloud_fallback_from_local = true`.
- **`/roles` now offers, applies and reports exactly the roles that work.** It listed eight roles but
  the council uses five: the picker hid `challenger` and `synthesizer`, offered the inert `embedding`,
  silently dropped `architect`, `security` and `embedding`, and one unknown entry in
  `council_roles.json` discarded every saved assignment. Assigning a role with no effect is now
  rejected with guidance; saved entries without effect are reported and kept; an assigned model that is
  not available is announced and shown as unavailable; the stored provider is honoured; and the saved
  assignments apply to `ask`, `chat`, `run` and the MCP server, not only the REPL. `velune doctor`
  shows what is really in force.
- **MCP `velune_ask` and sampling now run the real council.** They always answered "Council not
  available": the server built its own orchestrator with a missing argument and then called a method
  that does not exist. `velune mcp serve` now hands the server its runtime orchestrator; results carry
  `confidence` and `degraded`, and a timeout or total agent failure is reported as an error.

### Changed

- `/approve` is now a legacy alias for the execution modes (ask → manual, safe → auto,
  block → plan). `--yes` starts in Auto mode.
- **Premium council prompts are now opt-in.** The git-ignored `_premium.py` prompt layer used to override
  the committed prompts whenever the file existed, so the same version behaved differently on a
  developer machine, in CI and from PyPI. It now loads only with `VELUNE_PROMPT_LAYER=premium`
  (a missing or malformed layer warns and falls back to the committed prompts). `velune doctor` shows
  the active layer and council traces record it. Set the variable to keep using a local premium file.

---

## [0.9.8] - 2026-10-05

### Added

- **One-line installers.** `scripts/install.sh` (macOS/Linux/WSL) and `scripts/install.ps1` (Windows) install
  Velune into its own isolated environment with `uv tool install`. They work with no Python installed, or one
  that is too old or "externally managed" (PEP 668), and they can't conflict with other tools' packages.
  This is now the recommended install path in the README.
- **Richer inline Markdown.** Tables render with borders and wrap long cells instead of truncating;
  `` ```mermaid `` flowcharts (`graph`/`flowchart`, labelled and chained links, node shapes) draw as a
  box-drawing tree; fenced ASCII/bar charts are cropped to the terminal width instead of wrapped, so their
  alignment survives narrow terminals. Unsupported diagram types still show as code.
- **Live model catalogs for OpenAI, Anthropic and Gemini.** Each curated model list is now reconciled with
  the provider's live model listing, so retired models drop out and new chat models appear with the
  provider-reported context window (offline, the curated list is used unchanged). OpenAI reasoning models
  (`o*`, `gpt-5*`) now receive `max_completion_tokens` and no custom sampling instead of an HTTP 400.
- **Self-repairing memory database.** A damaged SQLite file ("database disk image is malformed") is moved aside
  as `<name>.corrupt-<timestamp>` and recreated at startup, instead of leaving every memory subsystem failed
  on each launch.
- Project provenance files: `AUTHORS.md`, `NOTICE`, `GOVERNANCE.md`, `.github/CODEOWNERS`,
  `docs/project-origin.md`; contribution-licensing terms in `CONTRIBUTING.md`; each GitHub release body now
  names its source tag, commit and repository.
- Documentation checks: tests keep `docs/slash-commands.md` in sync with the registered commands and keep
  relative Markdown links valid.

- **Model palette (`/model`, `/models`).** Typing `/model` or `/models` now
  opens a keyboard-driven picker in the same floating rectangle the command
  palette uses — arrow keys to highlight, Enter to switch (routed through the
  existing `/model use <id>` path, so persistence/recents/default-provider
  behave exactly as a hand-typed switch). Cyan-blue theming distinguishes it
  from the indigo command palette sharing that space. An empty or unreachable
  model catalog shows setup guidance instead of submitting a prompt or
  printing an error panel.

### Fixed

- `scripts/install.sh` (the macOS/Linux one-line installer) was excluded by a `.gitignore` rule for
  local scripts, so the README's `curl … | sh` command would have returned 404. A test now checks that
  every installer the README links exists and is tracked.
- **`velune doctor` is now the diagnostics command, and it only fails for real installation problems.**
  - A bare `velune doctor` runs the checks; it used to print help. `velune doctor check` still works.
  - It opens with an environment summary: Velune version, Python and interpreter path, OS/architecture,
    install location, the `velune` command on PATH, and the config and data directories.
  - It ends with a core verdict ("✓ Core installation is healthy"). Optional integrations, such as
    provider keys, Ollama or LM Studio, extras and GPU, are listed separately and no longer make the
    exit code non-zero. Scripts can rely on `velune doctor` exiting 1 only when the installation itself
    is broken.
  - `velune doctor --json` includes the environment and verdict. `doctor check --json` keeps its
    previous list format.
- `velune doctor` no longer creates `./.velune/` and an empty database in whatever folder it runs from.
  It also no longer reports a false failure when started from a read-only folder such as
  `C:\Windows\System32`.
- `velune doctor` no longer warns about the `velune` command on pipx / `uv tool` installs (including the
  one-line installer). It now reads which Python the launcher actually runs, instead of assuming the
  launcher sits next to `python.exe`.
- A fresh lean install no longer prints `ERROR` lines. Two messages are gone: "LanceDB startup failed: No
  module named 'lancedb'" (the `[rag]` extra is optional) and "no such table: sessions" (doctor opened
  an empty memory store for an unused folder). The summary banner no longer says FAIL when only an
  optional integration failed.
- **Optional extras installed broken or not at all.** `velune-cli[parsing]` allowed tree-sitter
  0.21/0.22, where every grammar failed to load and repository parsing silently fell back to regex.
  0.21 also had no wheel for Python 3.12+. `velune-cli[rag]` allowed `qdrant-client` versions without
  `query_points`, which broke every vector search at runtime, plus `pyarrow`/`lancedb` versions with no
  wheel for Python 3.13/3.14. The floors are now the oldest versions that pass the tests and have wheels
  everywhere. A broken grammar is logged and reported by `velune doctor` instead of being swallowed.
- **`pip install velune-cli` failing or crashing on machines that already had Python packages.** The core
  dependency floors were far below anything tested (`typer>=0.9`, `prompt-toolkit>=3.0.0`, `numpy>=1.24`,
  `orjson>=3.9`…). pip therefore kept stale copies already installed by other tools, and Velune crashed at
  runtime: for example, `typer<0.16` with `click>=8.2` breaks every `--help`. pip could also pick versions
  with no wheel for newer Pythons and fail with "Microsoft Visual C++ 14.0 is required". The floors are now
  the oldest versions that pass the test suite and ship wheels for CPython 3.10–3.14 on Windows, macOS and
  Linux. CI installs exactly those versions to keep it that way.
- **Misleading startup error.** Any import failure used to say "your Python installation is corrupted —
  reinstall Python", even when the real cause was an incompatible dependency. A dependency problem now names
  the package and its installed version and gives the upgrade/isolated-install command. Import failures
  while the CLI is being built (not only the first import) now get this message instead of a raw traceback.
- **`velune doctor` reporting failures on a correct install.** *Core Dependencies* listed the optional
  `qdrant_client` and so failed on every lean install. It now checks the real declared requirements,
  including minimum versions. *Qdrant in-process* is now a warning ("optional `[rag]` extra not installed")
  instead of a failure.
- Cost estimation no longer raises when `tiktoken` can't download its encoding file (offline or firewalled
  machines); it falls back to the word-count estimate.
- **Groq chat failed with HTTP 404 / 400.** The static model list kept models Groq had retired, and models
  discovered later were assumed to have a 131k-token window (`allam-2-7b` has 4k). Groq models now come from
  the live `/models` list with the real context window.
- **Gemini errors were all generic.** Gemini now raises the same typed errors as the other adapters (rejected
  key, rate limit with `Retry-After`, retired model, malformed request); the retired Gemini 1.5 and
  thinking-exp entries were replaced.
- **Anthropic key validation spent a billed completion** against a hardcoded model (a retired model made a
  valid key look broken). It now calls the free `/v1/models` endpoint.
- **`/doctor` tore up the full-screen UI** (its report was written to the real terminal, and ~20 blocking
  checks froze the app). It now renders through the REPL console and runs its checks in a worker thread.
- **Log lines were printed over the composer.** Console log handlers are muted, and structlog is routed
  through stdlib logging, while the full-screen app runs.
- **Misleading error hints.** Provider failures now suggest the real remedy (`/connect` for a rejected key,
  `/model` for a retired model, retry for rate limits); the "Council Failed" panel names retired models and
  `velune models refresh`; `velune provider list` fits an 80-column terminal.
- **Python 3.10:** `asyncio.TimeoutError` is not the builtin `TimeoutError` before 3.11, so first-chunk and
  health-check timeouts escaped their handlers; both are now caught.
- Lint (`ruff`), formatting and `pyright` regressions on `main`.

- **`velune health` crashed with a raw `ImportError` traceback** on every
  invocation — it imported a provider-metadata symbol removed in the
  provider-catalog consolidation. Repointed at `velune.providers.catalog`.
- **`provider status` / `provider test` / `provider inspect` / `provider api`
  always failed** with an internal "no current event loop" message instead of
  a real credential verdict — `asyncio.get_event_loop()` raises in a thread
  with no running loop on Python 3.12+, which is the normal CLI entry point.
  Fixed to match the working pattern already used by credential add/update.
- **Rich markup rendered as literal text** (`[bold magenta]...[/bold magenta]`)
  in `memory stats`'s architecture map and `project status` — both built
  styled text with `Text.assemble()`, which does not parse markup tags.
- **`config show` displayed a key `config get` rejected** (`providers.default`
  vs. the real `providers.default_provider`), and gave no indication of which
  `velune.toml` on disk a value actually came from when config resolution
  walks up past the workspace.
- **`models scan` could recommend a model it had just marked unhealthy** as
  the suggested default. The recommendation now prefers a healthy model and
  falls back to guidance pointing at the actual blocker when none are
  reachable.
- **`/models` with an empty catalog printed a red "No models available" error
  panel** and could be submitted as a prompt. It now opens the model palette
  (which explains the empty state and how to fix it) and no longer submits.
- Mojibake (`�`) in place of an em-dash in `--help` output on Windows, caused
  by `sys.stdout` defaulting to the active ANSI code page instead of UTF-8.

### Security

- Bumped `pyjwt` 2.13.0 → 2.15.1, `urllib3` 2.7.0 → 2.8.0, `virtualenv` 21.7.0 → 21.14.5 and `pip` 26.1.2 →
  26.2.1 in `uv.lock` (all transitive) to clear the open Dependabot alerts.
- Closed the mcp 2.x major-bump Dependabot PR (the 2.x low-level Server API is not yet supported).

- Bumped `cryptography` 49.0.0 → 50.0.0 (GHSA/Dependabot alert #8: PKCS#7
  Bleichenbacher oracle in a transitive dependency path; Velune does not use
  the affected API directly).
- Bumped `h2` 4.3.0 → 4.4.1 (Dependabot alert #9: duplicate `Host` header
  request-smuggling primitive in a transitive dependency of the optional
  `[rag]` extra; Velune does not use HTTP/2 directly).
- Master passphrase file (`master.passphrase`) is now encrypted at rest
  (Windows DPAPI, or AES-GCM with a machine-derived key elsewhere) instead of
  stored in clear text, with automatic one-time migration of any existing
  plaintext file. Addresses a CodeQL clear-text-storage finding.

### Changed

- The `[dev]` extra requires `twine>=7.0.0`: older twine can't read the Metadata-Version 2.5 that
  current Hatchling produces, so `twine check --strict` failed for contributors.
- `packaging` is now a core dependency. `velune doctor` uses it to evaluate Velune's own requirement
  markers and minimum versions.
- Removed the `openai`, `anthropic` and `orjson` dependencies. They were never imported (every provider uses
  plain `httpx`), and dropping them removes 7 packages from a default install, two of them Rust-compiled.
- Python 3.14 is officially supported (classifier and CI matrix).
- **Removed the unshipped Go launcher and Rust native module** (`ext/`) and their CI jobs. Neither was part of the
  PyPI package; the repository indexers now use the plain-Python helpers in `velune/repository/file_scan.py`
  (formerly `_native.py`), whose behaviour is unchanged.

- Minimal chat output: no "Velune" header above replies, a per-turn footer of just the token count (plus cost
  when known), and a one-line connection confirmation.
- Documentation reorganised: the public guides live in `docs/`; the architecture reference is kept private.
  `docs/development.md`, `docs/usage-guide.md` and `docs/slash-commands.md` were brought back in line with the
  code (commands, CI, bootstrap, file locations).
- `pyproject.toml` license metadata migrated to PEP 639 (`license =
  "Apache-2.0"` + `license-files`), replacing the legacy `{file = "LICENSE"}`
  form that duplicated the full license text into package metadata.
- README expanded with an explicit Apache-2.0 statement and a trademark/
  branding clarification.

## [0.9.7] - 2026-07-31

### Added

- **`velune doctor` reports terminal zoom-lock feasibility.** Investigated
  whether Velune could lock the host terminal's font-zoom shortcuts
  (`Ctrl +/-/0`, `Ctrl+scroll`, `Cmd +/-/0`) for the session across Windows
  Terminal, the legacy Windows Console Host (PowerShell/CMD), macOS
  Terminal.app, iTerm2, GNOME Terminal, Konsole, Alacritty, kitty, and the
  VS Code integrated terminal. None expose a session-scoped API for this —
  zoom is always resolved inside the emulator's own input layer before any
  byte reaches the child process — so no lock is implemented. `velune
  doctor` now detects the hosting terminal and surfaces this as a documented
  "warn," not a silent no-op; full per-terminal findings in
  docs/terminal-zoom-lock.md. Extended to cover
  WezTerm (Lua-configured `key_bindings`, resolved by its own `winit` event
  loop — same structural dead end, same verdict).

### Changed

- **The status bar and Rich console output inside the fullscreen REPL are now
  fully responsive to the terminal's actual column count, instead of looking
  best only at whatever width a developer happened to be testing at.**
  Re-investigated a report that the UI "looks optimized at 90% zoom but not
  100%": terminal zoom is not something a terminal app can observe or control
  at all (see docs/terminal-zoom-lock.md) — a
  text-mode app only ever sees a COLUMNS×LINES grid, so a narrower zoom level
  is indistinguishable from a narrower terminal window. Auditing every
  rendering surface in `velune/cli/fullscreen.py` found the home screen,
  composer, and prompt borders already fully width-driven, but two real
  responsiveness bugs: (1) `render_status_bar` concatenated every active
  segment (model, mode, context bar, git branch, MCP, background jobs,
  alerts, invalid keys, provider health, latency, throughput) with zero width
  awareness, so prompt_toolkit's non-wrapping status window would hard-clip
  the tail mid-segment whenever too many indicators were active for the
  available width — now it drops lower-priority segments in the documented
  priority order (never mid-word) and mathematically cannot exceed the given
  width, even in pathological cases; (2) the Rich `Console` feeding all
  panel/table/markdown output synced its `.size` by assignment on every
  write, which — because Rich's own `.size` *setter* permanently disables its
  live terminal auto-detection — pinned the console to whatever width was
  current as of the *previous* print, one print behind any resize, for the
  rest of the session. Replaced with `_LiveSizedConsole`, which overrides
  `.size` as a property that always re-reads the app's current width/height,
  matching the pattern already used by `_render_home`/`_render_status`. New
  coverage in `tests/test_statusbar_responsive_width.py` (status bar behavior
  from 40 to 200 columns) and `tests/test_fullscreen_ui.py` (console
  live-width tracking, including a test that fails against the old
  write-time-sync implementation).

- **Home screen banner renamed "VELUNE" → "VELUNE CLI"**, and the REPL's
  content column now fills the full terminal width by default instead of
  letterboxing into a fixed 100-column reading pane (still available via
  `display.content_max_width` in `velune.toml` for anyone who preferred it).
- **Renamed five slash commands whose names didn't say what they do.**
  `/login` → `/connect` (it pastes an API key into a provider, not a
  username/password sign-in), `/councilmodel` → `/roles`, `/optimus` →
  `/fast`, `/godly` → `/max` (now matching `/mode fast|max|normal`'s own
  vocabulary instead of a mismatched pair of nicknames), `/typify` →
  `/types`. Every old name keeps working as an alias — nothing breaks,
  tab-completion and `/help` just lead with the clearer name now.

### Fixed

- **Typing any command (e.g. `/models`) could suddenly dump a wall of
  "Provider X unavailable" panels — one per cloud provider you never even
  configured, repeating forever.** `ProviderRegistry` registers a lazy
  factory for every provider type it knows about, including ones with no
  stored API key, so `ProviderHealthMonitor`'s periodic poll reports
  `UNAVAILABLE` for those right alongside a genuinely broken *configured*
  provider — failing health for a provider you never set up isn't
  actionable. `ProactiveWatcher._run_periodic_checks` then alerted on every
  such still-unavailable provider on every 15s tick, unconditionally,
  forever (nothing publishes the `provider.health_changed` bus event its
  sibling handler expects, so this periodic path was the *only* thing ever
  generating these alerts). Since alerts only get drained and rendered on
  the next prompt submit (`poll_and_render_alerts`, called before dispatch
  regardless of what you type), a backlog accumulated over however many
  15s ticks passed since your last keypress would land all at once,
  looking like the output of whatever command you happened to type.
  Fixed: only alert for providers that are actually configured (a stored
  key, or a keyless local endpoint like Ollama/LM Studio), and only on the
  transition into `UNAVAILABLE` — tracked per-provider so a still-down
  provider is reported once, not re-queued every tick, while a fresh
  outage after recovery still alerts again. New coverage in
  `tests/test_proactive_watcher_health_alerts.py`.
- **The prompt composer no longer grows and shrinks unpredictably as you
  type — it now has a fixed idle height (3 rows) that grows with multiline
  content up to a hard ceiling (8 rows) and then freezes there for the rest
  of that draft**, instead of resizing every keystroke. The composer
  previously used a static `Dimension(preferred=1)`, but `HSplit`'s own
  layout algorithm hands any terminal rows left over after satisfying every
  child's *preferred* size up to each child's *max* — so in any terminal
  with a few spare rows it rendered pinned near its max regardless of
  content, and shrank again the moment the conversation pane above it grew
  enough to reclaim that space. That combination is what read as the box
  "zooming" in and out. Fixed with a content-driven height callback
  (`FullscreenREPLUI._prompt_window_height`) plus `dont_extend_height=True`,
  which stops `HSplit` from redistributing leftover rows to the composer at
  all — the conversation pane above absorbs all of it instead. Both bounds
  are configurable via `display.composer_min_lines`/`composer_max_lines` in
  `velune.toml`. Also gave the conversation pane its own mouse-wheel
  handling (`_ScrollableConversationWindow`) so wheel scroll over either
  pane routes through one consistent scroll path instead of fighting
  keyboard-driven scrolling. New coverage in `tests/test_composer_height.py`
  renders a real `Application` and reads `render_info.window_height` off the
  live layout rather than just unit-testing the height formula, specifically
  to catch this class of regression again.
  Separately: this does **not** touch the host terminal emulator's own
  font-zoom shortcuts (`Ctrl +/-/0`, `Ctrl+scroll`) — those are resolved by
  the terminal before any byte reaches Velune and were already confirmed
  unlockable from in-app code (see the "`velune doctor` reports terminal
  zoom-lock feasibility" entry above). If the composer above is what was
  growing/shrinking, this fixes it; if the terminal's own font size was
  changing, that's a terminal-emulator setting, not a Velune bug.
- **First-turn episodic-memory writes silently failed on a fresh launch.**
  `VeluneREPL._start_episodic_session()` runs once, synchronously, near the
  top of `run()` — before Tier-1 background warm-up (which owns
  `runtime.episodic_session_memory`) necessarily finishes, so the very first
  attempt could raise and get swallowed at DEBUG level, leaving
  `_episodic_session_id` pointing at a session row that was never inserted.
  Every turn recorded afterwards then failed `EpisodicMemory.record_turn()`'s
  `turns.session_id` foreign key. `entrypoint.py` was already calling
  `repl.on_warm_complete()` once Tier-1 finished, but the method didn't
  exist, so the call itself raised and did nothing. Implemented
  `on_warm_complete()` to retry `_start_episodic_session()` once Tier-1 is
  actually up, and made `EpisodicMemory.record_turn()` return `""` (not a
  phantom turn id) when the insert fails, so
  `MemoryLifecycleManager.record_turn()` doesn't enqueue embedding work for
  a row that doesn't exist.
- **`pip install velune-cli` now also registers a `velune-cli` command.**
  Root-caused a Windows report of "neither `velune` nor `velune-cli` is
  recognized" after a clean install. A from-scratch build → wheel inspection
  → clean-venv install → execution cycle confirmed the `velune` console
  script, its generated launcher, and PyPI publish state were all already
  correct — that half of the report was the well-known (and already
  README-documented) case of the interpreter's `Scripts`/`bin` directory not
  being on `PATH`. `velune-cli`, however, was a real gap: `[project.scripts]`
  only ever defined `velune`, so the name matching the PyPI distribution
  itself — the name users most naturally guess — was never a valid command
  regardless of `PATH`. Added it as a second `[project.scripts]` entry
  pointing at the same `velune.main:main`. Also removed the repo's
  `MANIFEST.in`: it is inert under the Hatchling build backend (sdist
  inclusion is controlled entirely by `[tool.hatch.build.targets.sdist]` in
  `pyproject.toml`) and had drifted to reference a `docs/CHANGELOG.md` path
  that no longer exists.
- **CHANGELOG/CI documentation drift.** The `[0.6.0]` entry below describes
  an Architecture Lint job, a 70%-minimum unit-test coverage gate, and a
  dedicated startup-performance-regression job as part of CI. None of the
  three are present in the current `.github/workflows/ci.yml` — that history
  is left as-written below rather than rewritten, but is called out here so
  the changelog isn't mistaken for a description of what gates a merge
  today. Current CI is: lint (ruff + pyright), targeted security checks
  (pip-audit, bandit, gitleaks, a `shell=True`/`create_subprocess_shell`
  regression grep, an `asyncio.run()` count check), the full OS/Python test
  matrix, a build check, and an install smoke test.

## [0.9.6] - 2026-07-18

### Added

- **API-key lifecycle management.** Stored keys now carry a real verification
  state (`verified` / `unverified` / `stale` / `invalid`) instead of a
  hardcoded "valid"; `velune login <provider>` verifies on save, `/providers`
  was rebuilt around the state model, and a rejected key (HTTP 401) observed
  at runtime is persisted so the next run fails fast at preflight with the
  one-command fix instead of burning a council cycle against guaranteed 401s.
- **Incremental repository cognition.** Warm prompts reuse a cached,
  delta-aware snapshot refreshed from filesystem events instead of rebuilding
  the full pipeline per prompt (32–130× faster warm turns).
- **Architectural convergence, phase 1.** The three-brain memory coordinator,
  context assembler, and intent classifier are wired into the live REPL turn
  path (previously built but orphaned), with turn recording feeding episodic
  memory.
- **Retrieval pipeline expansion.** Intent-aware retrieval planning, hybrid
  score normalization, and BM25 identifier subword tokenization — a
  natural-language query like "list users" now reaches `list_users` and
  `listUsers` symbols.
- **`/resource configure <postgres|mysql|supabase>`** — the missing piece of
  0.9.5's Resource Connector Framework: an interactive, encrypted credential
  prompt (pre-filled from `/resource discover` hints where available) that
  closes the gap where those three connectors were registered but had no way
  to ever receive credentials, so `/resource connect` always failed. Docker
  needs no configuration and continues to connect directly.
- Repository cognition actually runs end-to-end: `RepositoryIntelligenceEngine`
  and the `KnowledgeGraph` are now constructed and initialized (previously
  registered in a `module.py` no bootstrap path imported), and the workspace
  auto-index + "Repository Detected" banner fire on REPL entry.
- CLI onboarding restructured into a `velune/cli/onboarding/` package
  (`stages.py` / `logic.py`), with a dedicated `velune onboard` entry point
  that can resume an interrupted wizard run.
- Destructive slash commands are gated by a new `SlashCommand.permissions`
  "confirm" flag; `/memory clear` now asks before wiping memory.
- Command palette surfaces recently-used commands.
- Telemetry tracking for cognition, tokens, and usage; 8 new UI/widget/indexing
  integration tests.

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- **A bad API key no longer produces a fake "answer" and exit code 0.**
  Failed council agents used to return their error text as if it were a
  response; it flowed through candidate voting and rendered as the final
  summary while the command exited 0 behind 20+ raw logger lines. Failure
  sentinels are now dropped from the candidate pool, all OpenAI-compatible
  adapters (OpenAI, Groq, OpenRouter, Fireworks, Together, xAI) raise a typed
  authentication error on 401/403 in `infer`/`stream`/`embed`, and `velune
  ask` renders one actionable panel (naming the rejected provider and the
  `velune login` fix) and exits non-zero. Preflight also blocks when the only
  discovered models are Ollama manifest entries with the daemon down.
- **Production-readiness fix set:** single Ctrl+C now cancels generation in
  the fullscreen REPL; stream renderer finalizes on early cancel (no leaked
  thinking animation); resuming a session archives the live conversation
  first and adopts the resumed session id; `WebFetch` re-validates every
  redirect hop (SSRF); keyring-less credential fallback upgraded to a
  passphrase-derived key (PBKDF2) with legacy stores still readable; fast
  chat turns now actually hit the incremental cognition cache; reranker
  source-trust rekeyed to the real retrieval source labels; BM25 returns
  verbatim matches in 1–2 file corpora (negative-IDF degeneracy); `mcp`
  floored to a patched release (CVE-2026-59950).
- Restored `docs/CHANGELOG.md`, which had been deleted in a docs cleanup
  while still referenced by the PyPI project metadata, the sdist include
  list, and the GitHub Release notes generator.
- **Model picker showed unconfigured cloud providers as "installed."** Five
  call sites (`/model`, `/model discover`, `/councilmodel`, mode-based
  auto-selection) checked provider availability with
  `provider_registry.get(id) is not None`, which is always true for every
  built-in cloud provider regardless of whether an API key exists. Switched
  to the registry's real `check_provider_available()` (an API-key check),
  while exempting local models so Ollama isn't hidden by the same fix.
- Plain chat turns silently skipped semantic context retrieval — the REPL
  called a `HybridRetriever` method that didn't exist, and the failure was
  swallowed by a bare `except`.
- Plugin slash commands raised a silently-logged `ModuleNotFoundError` on
  every invocation (wrong import path).
- `VectorRetriever` derived Qdrant point IDs from Python's salted `hash()`,
  so re-indexing the same file could never overwrite its own prior vector;
  now a stable id, with a real `delete_by_ids()` wired into file removal.
- Filesystem scanner had no symlink-cycle guard.
- An `asyncio.run()` regression in CLI onboarding bypassed the single
  sanctioned `run_async()` entry point (caught by CI's own P0-1 regression
  guard, which was otherwise green on a stale cached run).
- Assorted CI-only failures now caught pre-merge: import-sort/`UP035` lint
  violations, 9 files with formatting drift the Lint job's fail-fast
  ordering had never actually reached, and a pyright `reportReturnType`
  error in the wizard chrome's key-binding merge.
- Deleted ~1500 lines of fully dead parallel retrieval/orchestration
  infrastructure with zero callers and zero tests.

## [0.9.5] - 2026-07-08

### Added

- **Resource Connector Framework** (`velune/resources/`) — reusable subsystem
  for connecting to local development resources (Docker, databases,
  Supabase), mirroring the provider/tool architecture so new connectors
  (Redis, Firebase, K8s, AWS) are a single subclass + `register()` call.
  `ResourceManager` is the single authorization choke point, integrating with
  the REPL `ApprovalMode` and the encrypted keystore; SQL statements are
  classified by risk (`SELECT` → READ, DDL → WRITE, `DROP` → ADMIN, with
  multi-statement batches escalated to prevent hidden-DROP injection).
  Ships with Docker (CLI-driven), PostgreSQL and MySQL/MariaDB (local-host-only
  enforced), and Supabase (SSRF-safe REST) connectors, plus a `/resource` REPL
  command (`list`/`discover`/`connect`/`disconnect`/`status`/`info`).
- **Native tool calling (foundation)** — `InferenceRequest`/`InferenceResponse`
  now carry OpenAI-format `tools`, `tool_choice`, and normalized `tool_calls`
  (`velune.core.types.inference.ToolCall`). The OpenAI, Groq/OpenRouter
  (inherited), OpenAI-compatible, Ollama, and Anthropic adapters send tool
  definitions and parse tool-call turns; the Anthropic adapter translates
  between the OpenAI normal form and Messages-API `tool_use`/`tool_result`
  blocks. Fully backward-compatible — requests without tools produce
  identical payloads to before.
- **`ToolLoopRunner`** (`velune/orchestration/tool_loop.py`) — bounded agentic
  infer → execute-tools → feed-results loop over the local `ToolRegistry` and
  (optionally) connected MCP servers, making MCP tools reachable by models for
  the first time. Every execution goes through `authorize_and_execute`
  (permission + hook enforcement); the default approval policy auto-allows
  read-only tools only and fails closed on approver errors, unknown tools, and
  oversized output. Covered by 16 contract tests with a scripted fake provider.
- **v1.0 readiness audit** — `docs/AUDIT_2026-07-07_V1_READINESS.md`:
  full-system audit with severities and the prioritized roadmap the tool-loop
  work implements.
- **NVIDIA NIM provider** — discovery backend for NVIDIA NIM cloud models
  (`velune/providers/discovery/nvidia_nim.py`), surfaced in `velune setup`
  and the provider catalogue.
- **Model registry cache** — persistent on-disk cache of discovered models
  (`velune/models/registry_cache.py`) so repeat scans and the first REPL
  prompt avoid redundant provider network calls.
- **`velune onboard`** — dedicated first-run setup wizard entry point that can
  resume an interrupted onboarding run.

### ![Improved](https://img.shields.io/badge/-Improved-blue?style=flat-square)

- Expanded and hardened provider discovery (Docker, OpenAI-compatible
  endpoints, Ollama, LM Studio, Google) with more reliable detection and a
  richer interactive `velune provider` / `velune models` command surface.

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- Resolved lint/format violations in the new provider discovery code that
  broke the CI Lint job (unused import, import ordering, explicit `zip(strict=)`,
  local-variable naming).

## [0.9.4] - 2026-06-28

### Added

- Go production launcher improvements for cross-platform startup and health checks.
- Rust native module foundation for optional hot-path repository operations.
- Repository Knowledge Graph for structured file, symbol, and relationship context.
- Repository Intelligence Engine for repository events and incremental graph updates.
- Native integration layer with pure-Python fallbacks when native wheels are unavailable.
- Cross-platform CI covering Python, Go, Rust, packaging, install smoke tests, and native benchmarks.

### ![Improved](https://img.shields.io/badge/-Improved-blue?style=flat-square)

- Faster startup paths for lightweight commands and launcher-assisted execution.
- More reliable native integration across supported operating systems.
- Stronger security checks, including dependency auditing, Bandit, and Gitleaks coverage.
- Broader CI/CD validation before release.
- Expanded tests for knowledge graph, intelligence engine, memory coordination, and native fallbacks.
- More reproducible build and artifact validation.

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- Cross-platform build issues in Go and Rust CI jobs.
- PyO3 compatibility for Rust unit-test linkage.
- Native fallback behavior when the Rust extension is not installed.
- CI failures from synthetic secret-like test fixtures.
- Release workflow checks for version/tag consistency and artifact validation.

## [0.9.3.5] - 2026-06-27

> Sprint 1 AI Foundation — Repository Knowledge Graph, Intelligence Engine, and
> Three-Brain Memory Coordinator, plus Go launcher, Rust native extensions,
> and a fully hardened cross-platform CI/CD pipeline.

### Added — Repository Knowledge Graph (`velune/knowledge/`)

- **SQLite-backed semantic graph** with typed nodes (file, module, class,
  function, method) and typed edges (imports, contains, inherits, defines).
  WAL mode + single `asyncio.Lock` write serialization + short-lived read
  connections keep the store fast and safe under concurrent access.
- **`KnowledgeGraphBuilder`** — converts a `RepositorySnapshot` into a full
  graph in a single atomic transaction; partial failures roll back cleanly.
- **`KnowledgeQuery`** — AI-optimized query layer: `context_for_file`,
  `find_by_label`, `summary_text`. Output is designed for direct LLM injection
  without post-processing.

### Added — Repository Intelligence Engine (`velune/intelligence/`)

- **Central coordinator** with event-driven change detection (3 s file-change
  poll) and git-state tracking (10 s interval). All events ride `CognitiveBus`.
- **`KnowledgeGraphPatcher`** — surgical incremental node/edge updates via
  `FK CASCADE`; avoids full graph rebuilds on every file change.
- **Typed `RepositoryEventType` constants** + factory helpers for subscribers
  (`repository.files_changed`, `index_updated`, `kg_patched`,
  `git_state_changed`, `profile_refreshed`, `engine_started/stopped`).

### Added — Three-Brain Memory Coordinator (`velune/memory/three_brain.py`)

- **Brain 1 Hot (Working)** — in-session `MemoryTurn` store.
- **Brain 2 Warm (Semantic)** — LanceDB ANN search via `SemanticMemory`.
- **Brain 3 Cold (Episodic)** — SQLite cross-session LIKE search via
  `EpisodicMemory`.
- `asyncio.gather` fan-out across all three brains; `KnowledgeQuery` augments
  warm-brain results with graph context.
- Subscribes to `repository.files_changed` → annotates `ThreeBrainResult`
  with `stale_file_count`.
- `as_context_block()` renders compact, LLM-injectable text; registered as
  `runtime.three_brain_coordinator`.

### Added — Go Launcher (`ext/go/`)

- Cross-platform Go launcher binary (`velune` executable) that discovers the
  correct Python interpreter (sibling `.venv` → `VIRTUAL_ENV` → PATH), relays
  OS signals (SIGINT/SIGTERM) to the child Python process, and manages the
  Velune CLI daemon lifecycle (`start` / `stop` / `status`).
- **`velune update`** — queries PyPI (`velune-cli`) for the latest version and
  upgrades via pip if a newer release exists (`--check` mode for scripts).
- **`velune --health`** — structured health check: Python binary, Python
  version, `velune` module importability, launcher version.
- Full test suite: version parsing, Python discovery, daemon PID file handling,
  process-alive checks, PyPI mock server tests.

### Added — Rust Native Extensions (`ext/rust/velune-native/`)

- **`sha256_file(path)`** — SHA-256 hex digest of a file; O(1) memory via
  64 KB streaming buffer; raises `OSError` on unreadable files.
- **`scan_directory(root, extensions, skip_names)`** — recursive directory
  walker with extension filtering and directory pruning; returns sorted
  absolute paths.
- Pure-Python fallbacks in `velune/repository/_native.py` — all callers use the
  same API regardless of whether the Rust wheel is installed.
- Unit tests covering determinism, empty files, missing files, directory
  skipping, and cross-implementation parity.

### Added — CI/CD

- **Go Launcher** jobs (ubuntu / windows / macos): `go build`, `go test -v`,
  `go vet` for the full launcher package.
- **Rust Native** jobs (ubuntu / windows / macos): `cargo fmt --check`,
  `cargo clippy -D warnings`, `cargo build --lib`, `cargo test --lib`.
- **Native benchmarks** (`benchmark-native`, `benchmark-scan`): build the
  Rust wheel via maturin, install it, run sha256 and scan_directory benchmarks,
  upload JSON results as artifacts (informational — never gates on perf
  thresholds since CI hardware is shared and variable).
- **Wheel install + REPL smoke** matrix expanded to 3 OS × 4 Python versions
  (3.10 – 3.13).
- **`ci-pass` gate job** — requires all matrix jobs before reporting green.

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- Benchmark jobs no longer use `--ci` performance-threshold mode; benchmarks
  are informational in CI and will never fail due to machine variance.
- Go setup action no longer references a nonexistent `go.sum` (this project has
  no external Go dependencies — all imports are stdlib).
- Rust `crate-type` now includes `rlib` alongside `cdylib` so that
  `cargo test --lib` can link the Rust test harness without a Python runtime.
- `velune update` PyPI URL corrected from `/pypi/velune/` to `/pypi/velune-cli/`.

### ![Tests](https://img.shields.io/badge/-Tests-lightgrey?style=flat-square)

- 139 tests passing — 42 new for Three-Brain Memory, 41 for Intelligence Engine,
  41 for Knowledge Graph, plus cross-platform CI matrix (3 OS × 4 Python).

## [0.9.3] - 2026-06-24

> Promotes `0.9.3-beta.1` to a stable release and lands a command-architecture
> and developer-experience pass on the interactive REPL. No behavioral changes
> to the startup/cognition model introduced in the beta — see `0.9.3-beta.1`
> migration notes if upgrading from `0.9.2` or earlier.

### Changed — Command architecture & UX

- **`/cognition` renamed to `/index`.** The primary verb is now `/index`
  (`init` · `quick` · `standard` · `deep` · `status` · `cancel` · `rebuild`),
  matching the mental model developers bring from other tools. `/cognition`
  and `/cog` remain as back-compat aliases; all in-app hints now point at
  `/index`. (`velune/cli/slash_dispatcher.py`, `velune/cli/repl.py`,
  `velune/cli/app.py`)
- **`project` is the primary shell noun.** `velune project …` is now the
  canonical command group (mirroring the REPL's `/project`); `velune workspace`
  stays as a hidden alias for existing scripts and muscle memory.
  (`velune/cli/registry.py`)
- **`/mode` is now a single switcher.** `/mode fast|max|normal` change the
  session mode (friendlier successors to `/optimus`, `/godly`, `/normal`, which
  still work), and `/mode` / `/mode status` show the current settings.
  (`velune/cli/repl.py`)
- **Categorized `/help`.** The 40+ command surface is grouped into scannable
  sections (Session · Workspace · Models · Council · Modes · Memory · Code ·
  Git · Extend · System) instead of one flat table, with a Tab-completion tip.
  (`velune/cli/repl.py`, `velune/cli/autocomplete.py`)

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- **Alias-collision guard.** The slash registry now warns when a name or alias
  would silently shadow another command (e.g. `/h` mapping to both `/help` and
  `/history`), turning a latent UX bug into a visible, test-caught failure.
  `/h` resolves to `/help`; the stale `/status` alias on `/mode` was removed so
  it no longer clashes with the shell's `velune status`.
  (`velune/cli/slash_commands.py`)
- **Structured error panels** replace ad-hoc yellow/red strings in the model,
  council, and discovery flows (`NoModelsAvailableError`,
  `ProviderUnavailableError`, unexpected-error rendering), giving consistent,
  actionable recovery hints. (`velune/cli/repl.py`)

### ![Added](https://img.shields.io/badge/-Added-success?style=flat-square)

- **Regression tests** locking in alias integrity, the `cognition`→`index`
  rename, `/mode` consolidation, and `/help` categorization.
  (`tests/test_slash_registry.py`)

## [0.9.3-beta.1] - 2026-06-23

> **Pre-release.** This beta introduces a re-architected startup path and an
> explicit, user-driven cognition model. See the Migration Notes below before
> upgrading from `0.9.x`.

### Changed — Startup architecture

- **Instant startup with explicit, on-demand cognition.** The REPL no longer
  runs automatic repository cognition (indexing) on launch. The CLI opens
  immediately; you connect a model, open a project, and run cognition only when
  you ask for it. (`velune/cli/repl.py`, `velune/repository/cognition.py`)
- **New startup flow:** `velune` → CLI opens instantly → connect model →
  open project → run cognition.

### Added — Workspace, model & cognition commands

- **Workspace management** via `/project`
  (`open <path>` · `close` · `status` · `list` · `add <path>`). Recently-opened
  workspaces are remembered so the picker can reopen them instantly.
  (`velune/cli/workspaces.py`, `velune/cli/slash_dispatcher.py`)
- **Model registry + local model discovery** via `/model`
  (`discover` · `connect <id>` · `use <id>` · `list` · `status` ·
  `remove <id>`). `/model discover` finds locally available models (e.g. Ollama).
- **Manual cognition** via `/cognition`
  (`quick` · `standard` · `deep` · `status` · `init` · `cancel` · `rebuild`).
  `quick` scans manifests only; `standard`/`deep` build a full symbol index.

### ![Removed](https://img.shields.io/badge/-Removed-critical?style=flat-square)

- **Automatic repository cognition on startup.** Indexing is now opt-in through
  the `/cognition` command. This is the headline behavior change in this release.

### ![Performance](https://img.shields.io/badge/-Performance-blueviolet?style=flat-square)

- Startup no longer blocks on indexing or a second model-reachability probe;
  cognition cost is paid only when explicitly requested.

### Migration Notes

- **Indexing is no longer automatic.** After opening a project, run
  `/cognition standard` (or `quick`/`deep`) to build the symbol index that
  earlier versions built silently at launch.
- **Connect a model explicitly.** Use `/model discover` then
  `/model connect <id>` (or `/model use <id>`) before running cognition or chat.

## [0.9.2] - 2026-06-23

### Changed — Packaging (lean install)

- **Lean default install.** Heavy/compiled dependencies are moved out of the
  base install into opt-in extras so `pip install velune-cli` resolves fast and
  cleanly on every platform. Core dependencies dropped from ~38 to 21 with no
  heavy compiled wheels. New extras: `[rag]` (lancedb, pyarrow, qdrant-client),
  `[parsing]` (tree-sitter grammars), `[telemetry]` (opentelemetry), `[git]`
  (gitpython); `[all]` aggregates everything. Every gated feature degrades
  gracefully when its extra is absent (e.g. semantic search becomes a no-op
  while lexical search and chat keep working). (`pyproject.toml`)

### Changed — Startup performance

- **`velune --version` is now near-instant** (~1.6s → ~0.04s). The console
  script entry point is `velune.main:main`, which fast-paths `--version`
  without importing the command graph or runtime. The Typer app is built
  lazily instead of at import time. (`velune/main.py`, `velune/cli/app.py`)
- **`velune <cmd> --help` no longer bootstraps the runtime** (~3.9s → ~1.6s):
  the root callback skips full-subsystem initialization when help is requested.
- Removed a redundant second Ollama reachability probe on REPL startup.

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- First run with no providers and a non-interactive stdin now prints the
  `velune setup` hint and exits cleanly instead of blocking on a confirmation
  prompt or entering an unusable REPL. (`velune/cli/app.py`)
- The `llama-cpp-python` adapter error message no longer references the removed
  `[llamacpp]` extra. (`velune/providers/adapters/llamacpp.py`)
- `MANIFEST.in` now references the correct `docs/CHANGELOG.md` path.

### Added — Quality

- **Test suite wired into CI.** The `pytest` suite (350 tests) now runs in CI
  across {Linux, macOS, Windows} × {3.11, 3.13} and gates merges and releases;
  `asyncio_mode = "auto"` is configured under `[tool.pytest.ini_options]`.
- README documents `pipx install velune-cli`, the `python -m velune` fallback,
  and the Windows PATH note for the "`velune` is not recognized" case.

### Added — Providers

- **Cohere** provider adapter — native Chat API with preamble/history conversion,
  streaming, and `command-r-plus` / `command-r` model catalog.
  (`velune/providers/adapters/cohere.py`)
- **DeepSeek** provider adapter — OpenAI-compatible API at `api.deepseek.com`;
  supports DeepSeek-R1 and DeepSeek-Coder. (`velune/providers/adapters/deepseek.py`)
- **Mistral** provider adapter — La Plateforme REST API; Mistral Large, Codestral,
  and Mixtral models. (`velune/providers/adapters/mistral.py`)
- **NVIDIA NIM** provider adapter — OpenAI-compatible API at `integrate.api.nvidia.com`;
  hosts Llama, Mistral, and partner NIM models. (`velune/providers/adapters/nvidia.py`)

### Added — Git Integration

- **GitHub and GitLab REST clients** — `velune/integrations/github.py` and
  `gitlab.py` implement push-branch, create-PR/MR, fetch-issue, and
  post-comment operations using each platform's REST API.
- **`/push` REPL command** — pushes the current branch to `origin` (with optional
  `--force`). (`velune/cli/slash_dispatcher.py`)
- **`/pr` REPL command** — creates a pull request (GitHub) or merge request
  (GitLab) for the current branch from inside the REPL.
- **`/issue <number>` REPL command** — fetches a GitHub/GitLab issue by number
  and injects the title, body, and labels as conversation context.
- **`/sandbox` REPL command** — shows the active sandbox type (subprocess or
  Docker) and its configuration status.

### Added — Code Intelligence

- **`velune/analysis/` package** — code intelligence tools running locally without
  an LLM call:
  - `linter.py` — runs `ruff` / `pyflakes` and surfaces structured diagnostics.
  - `refactor.py` — detects code smells (long functions, deep nesting, high
    complexity) and returns ranked findings.
  - `type_inferrer.py` — suggests type annotations for unannotated function
    signatures using AST analysis.
  - `symbol_search.py` — fast symbol and definition lookup across the indexed workspace.
- **`/lint [file]` REPL command** — lint a Python file and display Rich diagnostic output.
- **`/refactor <file>` REPL command** — detect code smells with severity rankings.
- **`/typify <file>` REPL command** — suggest type hints for unannotated functions.

### Added — Declarative Plugin System

- **`velune/plugins/declarative/` package** — Markdown-based plugin manifests:
  declarative agents (`agent.py`), slash commands (`command.py`), skills
  (`skill.py`), and a filesystem scanner (`scanner.py`).
- **SKILL.md injection** — plugins can ship a `SKILL.md` that is automatically
  appended to the council's system context when the plugin is active.
- **`/plugin` REPL command** — list, enable, disable, and reload declarative
  plugins without restarting the session.
- **Lifecycle hook system** (`velune/hooks/`) — a typed hook dispatcher and executor
  that fires `pre_tool` / `post_tool` events; plugins register handlers via
  their manifest.

### Added — Background Service

- **`velune/daemon/` package** — a background Velune CLI service (`server.py`) with
  an IPC transport (`transport.py`) and a client (`client.py`).
- **`velune daemon start|stop|status`** CLI subcommands to manage the service.

### Added — CLI Subcommands

- **`velune workspace`** subcommand group — `init`, `status`, `graph`, `list`,
  `open`, `remove`. `workspace graph` renders an interactive dependency tree
  from `velune/observability/workspace_graph.py`.
- **`velune session`** subcommand group — `list`, `delete`, `export`.
- **`velune provider`** subcommand group — `add`, `remove`, `test`, `list`, `status`.
- **`velune config`** subcommand group — `get`, `set`, `show`.
- **`velune usage`**, **`velune quota`**, **`velune health`** commands for
  analytics and provider monitoring.
- **`velune logs`** (alias for `trace`) — view or follow the execution event
  stream from the current workspace.
- **`velune status`** (alias for `context`) — show index freshness, file counts,
  and cognitive-core record counts without starting the full runtime.
- **`velune pipeline`** (alias for `retrieval`) — trace a retrieval query through
  the BM25 + vector + graph pipeline and show per-stage scores.
- **`velune memory`** subcommand group — `inspect`, `clear`, `compact`.

### Added — REPL Commands

- **`/council <task>`** — force the full council tier regardless of task
  complexity classification.
- **`/new [title]`** — start a fresh conversation while keeping project memory.
- **`/project [name|path]`** — switch or manage project workspaces from within
  the REPL.
- **`/bench [run]`** — view stored benchmark results or trigger a new empirical
  capability run.
- **`/graph`** — render a hierarchical tree of knowledge graph entities for the
  current workspace.
- **`/hunk`** — toggle hunk-by-hunk review mode; each proposed file edit is
  shown and approved individually before being applied.
- **`/undo`** — revert the last Velune CLI-generated git commit, leaving the changes
  staged for inspection.
- **`/approve [safe|ask|block]`** — set the tool/command approval gate for the
  session.
- **`/hooks`** — list all active lifecycle hooks and their configuration source.
- **`/stats`** — show session statistics: tokens used, estimated cost, turn
  count, and uptime.
- **`/history`** — show the REPL command execution history for the current session.
- **`/pull [model-id]`** and **`/delete <model-id>`** — download or delete
  Ollama models from within the REPL with live progress output.
- **`/mcp`** subcommands — `servers`, `tools`, `resources`, `connect <name>`,
  `disconnect <name>`, `refresh <name>` — inspect MCP connections without
  leaving the REPL.

### ![Security](https://img.shields.io/badge/-Security-yellow?style=flat-square)

- **Isolated `llama-cpp-python` from the default install set** to eliminate the
  `diskcache ≤ 5.6.3` transitive vulnerability (unsafe pickle deserialization — no
  patched version exists). The `[gguf]` optional extra now installs only the
  `gguf` metadata library, which is unaffected. In-process GGUF inference is
  available via the new `[llamacpp]` extra (`pip install 'velune-cli[llamacpp]'`),
  which is deliberately excluded from `[all]`. `pip-audit` now reports
  **no known vulnerabilities** on a default install. (`pyproject.toml`,
  `velune/providers/adapters/llamacpp.py`)

### ![Added](https://img.shields.io/badge/-Added-success?style=flat-square)

- **Intent reconstruction** — new `velune/cognition/intent.py` with `IntentClassifier`
  and `IntentType` enum (EXPLAIN / GENERATE / REFACTOR / DEBUG / REVIEW / QUESTION / COMMAND).
  Zero-latency keyword + word-boundary scoring; wired into `ContextOrchestrationEngine`
  as Phase 0 on every prompt. (`velune/cognition/intent.py`)

- **Council pipeline** — `CouncilRunner` orchestrates the full planner → coder →
  reviewer → debate → synthesizer pipeline. Cycle exhaustion escalates REVISE to REJECT
  automatically. (`velune/cognition/council_runner.py`)

- **DebateSession** — scores and ranks council proposals using challenger severity and
  reviewer decision; produces structured audit reports for the synthesizer.
  (`velune/cognition/council/debate.py`)

- **Multi-model role dispatch** — `ContextOrchestrationEngine.execute()` routes requests
  through `CouncilRunner` when a `CouncilAgentFactory` is configured; degrades
  gracefully when no factory is present. (`velune/orchestration/engine.py`)

- **WebSocket MCP transport** — `WebSocketConnection` implements the `MCPConnection`
  contract over JSON-RPC 2.0 on `ws://` and `wss://` URLs, with SSRF URL validation,
  per-call timeout guards, and optional resource discovery.
  (`velune/mcp/transports/websocket.py`)

- **`/doctor` council panel** — new "Council" category in `velune doctor` output shows
  role assignment coverage (roles → model IDs) or warnings for unmapped roles.
  (`velune/cli/commands/doctor.py`)

- **Async background tasks** — long `/run` tasks no longer block the REPL prompt.
  - `/run --bg <task>` submits a task to the background and returns immediately.
  - The status bar shows `⚙ N bg` while jobs are running.
  - New `JobRegistry` with `JobRecord` (ID, name, status, phase, elapsed, preview)
    and `JobStatus` enum (PENDING / RUNNING / COMPLETED / FAILED / CANCELLED).
    (`velune/core/task_registry.py`)

- **`/jobs` command** — list or cancel background jobs.
  - `/jobs` renders a live Rich table of all submitted jobs with color-coded status.
  - `/jobs cancel <id>` cancels a running job and clears its loop-detector state.

- **`/dashboard` command** — live progress dashboard.
  - Full-screen Rich `Live` layout: jobs table (top ⅔), alerts + provider health
    panels (bottom ⅓). Refreshes every 500 ms; press Enter or Ctrl+C to exit.
    (`velune/cli/display/dashboard.py`)

- **Error self-healing with exponential backoff** — the council orchestrator now
  automatically retries transient `ProviderConnectionError`, `InferenceError`, and
  `TimeoutError` failures up to `config.providers.max_retries` times (default 3),
  with randomized exponential backoff (`min(base × 2^(attempt-1), 30s) × jitter`).
  Each retry emits a `retry.attempt` event on the `CognitiveBus`.
  (`velune/core/retry.py`, `velune/cognition/orchestrator.py`)

- **Error loop detection** — sliding-window circuit breaker stops infinite retry
  cycles. `ErrorLoopDetector` fingerprints each exception (SHA-1 of type + message
  prefix) and trips after 3 occurrences within a 5-minute window, emitting a
  `retry.loop_detected` event and raising immediately rather than retrying.
  (`velune/core/loop_detector.py`)

- **Proactive issue detection** — `ProactiveWatcher` subscribes to `CognitiveBus`
  events and surfaces problems before the user asks.
  - `job.failed` → WARN alert
  - `retry.loop_detected` → DANGER alert
  - `provider.health_changed` (degraded/unavailable) → WARN/DANGER alert
  - `context.threshold_crossed` (70 % / 90 %) → WARN/DANGER alert
  - Periodic check (every 15 s) scans provider health manifests for UNAVAILABLE states.
  - Unread alerts drain after each REPL prompt and render as Rich panels above the
    input line. The status bar shows `⚠ N` for pending alerts.
  - `AlertStore` (ring-buffer, max 20 entries) and `ProactiveWatcher` registered in
    the service container at startup / shutdown. (`velune/proactive/`)

- **52 new unit tests** covering loop detection, retry policy, job registry,
  proactive watcher, and dashboard builders (all passing).

### Refactored

- **`velune/cli/slash_dispatcher.py`** (new) — extracted `_build_registry` and
  `_load_file_commands` from `VeluneREPL`. `repl.py` reduced by ~440 lines
  (4,138 → 3,697).

- **`velune/cli/stream_renderer.py`** (new) — extracted streaming / non-streaming
  render loop from `_handle_prompt` into `StreamRenderer.render()` returning
  `RenderResult(full_content, tokens_used, interrupted)`.

- **Provider fallback** — `ProviderRouter.get_ordered_candidates()` returns all viable
  candidates in capability-score order; `BaseCouncilAgent` iterates fallback providers
  on failure.

- **Lineage search** — `MemoryLifecycleCoordinator.get_lineage_warnings()` now
  delegates to `LineageStore.query_continuity_warnings()` instead of returning `[]`.

- **Diff parsing** — `CoderAgent._parse_diffs()` replaced with `parse_with_fallback()`
  from `velune/execution/edit_formats/registry.py`.

- **Plugins** — deleted `velune/plugins/schemas.py` (legacy `PluginManifest`); updated
  `PluginRegistry` and `PluginLoader` to use `DeclarativePluginManifest` and an inline
  `PluginManifest` dataclass respectively. Deleted `velune/context/window.py` (legacy
  `ContextWindowTracker`); `estimate_tokens()` now lives in `token_counter.py`.

### ![Changed](https://img.shields.io/badge/-Changed-blue?style=flat-square)

- `StatusBarState` gains `bg_job_count` and `alert_count` fields; `render_status_bar`
  renders them as warn-coloured segments only when non-zero. (`velune/cli/statusbar.py`)
- `RuntimeBootstrapper.bootstrap()` registers `JobRegistry` and `AlertStore` in the
  service container at startup. (`velune/kernel/bootstrap.py`)
- `_async_main()` now starts `ProactiveWatcher` after `lifecycle.startup()` and
  cleanly stops it in the `finally` block. (`velune/kernel/entrypoint.py`)

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- **Intent classifier word boundaries** — `_score()` now uses `\b` anchors so
  `"build"` no longer fires on `"rebuild"` and `"implement"` no longer fires on
  `"implementation"`. Debug signals use substring matching to catch `"KeyError"` etc.

- **`velune/plugins/registry.py`** — `register_plugin` now calls
  `_extract_hook_names()` which handles both declarative (hooks JSON file) and legacy
  (inline `hooks` list) manifest shapes.

### ![Tests](https://img.shields.io/badge/-Tests-lightgrey?style=flat-square)

- `tests/test_intent.py` — 7 intent-type test classes + confidence + engine integration
  tests (28 cases total).
- `tests/test_council_runner.py` — happy path, revise-then-approve, reject-on-exhaustion,
  failure isolation, `DebateSession` unit tests, helper function tests (21 cases).
- Updated `tests/test_mcp_phase2.py` — `test_unsupported_transport_raises` replaced by
  `test_returns_websocket_connection` now that WebSocket is implemented.

## [0.9.1] - 2026-06-14

This is a **stabilization and trust-recovery** release. It cuts the runtime-hardening
and packaging-correctness work that had accumulated on `main` since `0.9.0` into a
properly tagged, reproducible PyPI artifact. There are no new features and no breaking
changes — `pip install --upgrade velune-cli` is a safe, drop-in update.

### ![Security](https://img.shields.io/badge/-Security-yellow?style=flat-square)

- **Windows PATH-hijack guard now enforced.** `_is_trusted_path` previously returned
  `True` unconditionally on Windows, so a malicious binary planted earlier in `PATH`
  would be executed. The resolved binary must now live under a system/program-install
  root, the interpreter's own environment, or a workspace venv — matching the existing
  POSIX behavior. (`velune/execution/command_spec.py`)
- **Interpreter inline-code execution blocked.** Allowlisted interpreters could run
  arbitrary program text with no approval gate (`python -c …`, `node -e/--eval/-p …`,
  including Python short-flag clusters like `-Ic`). These flags are now rejected;
  running a *file* is still permitted, and agent-authored files must pass the
  `DiffPreview` write-approval flow before they can be run.
- **Execution-model documentation corrected for honesty.** SECURITY.md and
  docs/THREAT_MODEL.md now describe the execution layer as a *managed, resource-limited
  execution environment* — explicitly **not** an OS-level sandbox — and document the
  residual risk (allowlisted interpreters/build tools run workspace files as the user)
  plus the OS-isolation roadmap. README's architecture label updated accordingly.
- Added Bandit static analysis to CI (gates on medium+ severity) and gitleaks secret scanning.
- Resolved Bandit high/medium findings: marked the non-cryptographic workspace-slug SHA-1 with `usedforsecurity=False`, and gave the Ollama HTTP client a bounded default timeout (60s, 5s connect) so non-streaming calls cannot hang indefinitely.

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- **Subprocess pipe-buffer deadlock in the execution sandbox.** `SubprocessSandbox.execute`
  read child output via `communicate()` only *after* the poll loop saw the process exit.
  A child that wrote more than the OS pipe capacity (~64 KiB) blocked on `write()`, never
  exited, and was killed as a false timeout with **all output lost** — affecting any normal
  test run, verbose build, or `pip install`. Both pipes are now drained concurrently on
  dedicated threads while the process runs, into a per-stream memory-bounded buffer
  (default 10 MiB, configurable via `max_output_bytes`). This removes the deadlock, bounds
  parent memory against runaway producers, and preserves partial output on timeout.
  (`velune/execution/sandbox.py`)

### ![Added](https://img.shields.io/badge/-Added-success?style=flat-square)

- **`velune doctor` runtime path-safety check.** A new Security-category diagnostic resolves
  each allowlisted executable via the same `shutil.which` lookup the sandbox uses and
  validates it against the real `_is_trusted_path` guard, surfacing any tool that resolves
  to an untrusted location (PATH-hijack candidate or non-standard install the sandbox will
  refuse to run). Makes the PATH-hijack guarantee observable rather than silent.
  (`velune/cli/commands/doctor.py`)

### ![Changed](https://img.shields.io/badge/-Changed-blue?style=flat-square)

- CI test matrix expanded to **Ubuntu / Windows / macOS × Python 3.11 / 3.12 / 3.13**.
- Release pipeline now publishes to PyPI via **OIDC trusted publishing** (no long-lived token); removed the `continue-on-error` that silently swallowed failed publishes.
- Release & CI builds are now **reproducible** (`SOURCE_DATE_EPOCH` pinned to the commit, `[tool.hatch.build] reproducible = true`) and validated with `twine check --strict`.
- Release pipeline now asserts the git tag matches `velune.__version__` before building, so a mistagged release fails fast.
- Coverage reporting made honest: shrank the `omit` list from ~70 modules to only un-unit-testable surfaces (TTY/daemon/live-network/optional-native). Full-codebase coverage is now measured (~21%) with a CI floor of 20%.
- Migrated the event-bus `Event` model from Pydantic v1 `class Config` to `ConfigDict` (removes a deprecation warning, forward-compatible with Pydantic v3).
- Dependabot now groups minor/patch bumps into single PRs and uses the correct GitHub reviewer handle.

### ![Added](https://img.shields.io/badge/-Added-success?style=flat-square)

- New CI **`build`** + **`install-smoke`** jobs: reproducible build, strict metadata validation, pure-python wheel assertion, and a cross-platform (Ubuntu/Windows/macOS × Py 3.11/3.13) wheel-install + `velune --version`/`--help` REPL smoke test.
- Python 3.13 classifier, `Typing :: Typed` classifier, and a `Documentation` project URL in `pyproject.toml`.
- Unit tests for `execution/validator.py` (16% → 90% coverage).
- **CLI Design Modernization** — Comprehensive frontend redesign for professional appearance
  - Modern startup banner with clean, spacious layout
  - Refined REPL prompt with sophisticated color palette (blue primary + gold accent)
  - Simplified prompt display: only shows context bar when >40% full
  - Updated error rendering with cleaner panel formatting
  - Enhanced theme colors with semantic tokens (muted, accent)
  - Better visual hierarchy throughout terminal interface

## [0.9.0] - 2026-06-12

### ![Security](https://img.shields.io/badge/-Security-yellow?style=flat-square)

- Plugin sandbox status: Plugin sandbox remains unimplemented or disabled for standard CLI operations.
- Removal of `run_until_complete` anti-pattern: Cleaned up all async loop management and centralized loop execution in `entrypoint.py`.
- Security audit suite extension: Centralized static and runtime vulnerability controls.

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- Fixed memory lifecycle shutdown duplication to prevent multiple DB closure errors.
- Fixed Ollama context-window detection to correctly read local model metadata.

### ![Changed](https://img.shields.io/badge/-Changed-blue?style=flat-square)

- Consolidated AST parser logic into a unified syntax parsing layer.
- Consolidated council orchestrators to streamline Planner/Coder/Reviewer loops.
- Modernized CLI theme, refined color palettes, updated startup banner, and context trackers.
- Reconciled documentation and cleaned up dead MCP CLI commands.

### ![Removed](https://img.shields.io/badge/-Removed-critical?style=flat-square)

- Removed superseded `tests/` and `scripts/` directories entirely from the repository.

## [0.9.0-beta] — 2026-06-12

### Overview

**Public Beta Release** — All Phase 0-1 systems verified and integrated. Ready for early adopters.

### Architecture & Verification

- **Known Issues Resolution** — All 10 critical issues resolved:
  1. shell=True blocking (security)
  2. asyncio.run() consolidation (correctness)
  3. CognitiveFirewall prompt injection tests passing
  4. CapabilityLevel aliasing prevention verified
  5. SQLite WAL concurrency tests passing
  6. VeluneConfig single-source-of-truth enforced
  7. CouncilState single shape enforced
  8. Event history deque(maxlen=1000) in place
  9. CouncilExecutionBudget enforcement tested
  10. SSRFGuard blocking private metadata endpoints

- **Architecture Boundary Verification** — All 270 Python files pass 8 layer boundary rules
  - Kernel ↚ CLI/Cognition (OS layer isolation)
  - Providers ↚ Cognition/CLI (infrastructure isolation)
  - Memory ↚ Cognition/CLI (persistence layer)
  - Retrieval ↚ CLI (data access isolation)
  - Telemetry ↚ Cognition (observability separation)

- **Test Coverage** — 581/635 tests passing (91.6%)
  - All critical routing and security tests passing
  - 48 non-critical test failures isolated for Phase 2
  - 6 collection errors in experimental features (dual-path retrieval)

- **Fixed Integration Issues**
  - Added structlog dependency (telemetry logging)
  - Fixed @contextmanager import in logging.py
  - Fixed ContextBudget dataclass field ordering
  - Corrected CrossEncoderReranker naming
  - Fixed test_mcp_server.py syntax error

### Beta Release Status

- All documented commands verified and functional
- Hardware detection and tier classification working
- Provider health monitoring implemented
- Multi-model council orchestration stable
- Session persistence and memory tiers operational
- MCP server integration available

### Known Limitations (Phase 2+)

- Startup time 3.6s (target 3.0s) — optimization planned
- 48 failing tests deferred to Phase 2 (incremental indexing, streaming repair, prompt adaptation)
- Dual-path retrieval disabled (experimental feature)
- Cloud provider integration incomplete for some APIs

### ![Security](https://img.shields.io/badge/-Security-yellow?style=flat-square)

- All OWASP top 10 checks passing
- Architecture lint enforced (no shell=True, asyncio.run isolated)
- Keyring-based secret storage for API keys
- Sandbox execution for arbitrary code
- SSRF guard blocks private IP ranges

## [0.6.0] — 2026-06-12

### ![Added](https://img.shields.io/badge/-Added-success?style=flat-square)

- **Provider Health Monitoring** — Real-time health tracking with CapabilityManifest
  - Background polling every 30 seconds
  - Health status (HEALTHY/DEGRADED/UNAVAILABLE)
  - Estimated latency tracking (5-call rolling average)
  - Rate limit monitoring
- **Health-Aware Routing** — Router considers provider health for model selection
  - Filters unavailable providers
  - Prefers healthy providers
  - Latency-sensitive task optimization
- **Startup Performance Monitoring** — CI check for startup time regression (<3s threshold)
- **Comprehensive CI/CD Pipeline** (`CI_PASS` gate blocks merge on failure)
  - Lint (ruff + pyright)
  - Security (pip-audit, shell=True check, asyncio.run() check)
  - Architecture Lint (8 layer boundary rules)
  - Unit Tests (70% coverage minimum)
  - Integration Tests (on main/PRs)
  - Build Check
  - Startup Performance (main only)
- **Latency Recording** — All providers auto-record call latency
  - Synchronous calls: total time
  - Streaming calls: TTFT (time-to-first-token)
- **Architecture Linting Script** (`scripts/check_architecture.py`)
  - AST-based import analysis
  - 8 layer boundary rules
  - 0 external dependencies
- **Automated Dependency Updates** via Dependabot
  - Weekly pip updates
  - Weekly GitHub Actions updates
  - Manual review required (no auto-merge)
- **Pre-Commit Hooks** — Auto-format and lint before commit
- **Type Checking** — Pyright configuration with standard mode
- **Enhanced Code Coverage** — Branch coverage + exclusion rules

### ![Changed](https://img.shields.io/badge/-Changed-blue?style=flat-square)

- Updated all provider adapters to record latency
  - Anthropic, OpenAI, Google, Groq, HuggingFace, LM Studio, Ollama, LlamaCpp
- Enhanced ruff configuration with 8 rule categories (E, W, F, I, B, C4, UP, N)
- Improved pytest configuration (timeouts, coverage reporting)
- Reorganized pyproject.toml with comprehensive tool configurations

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- Replaced `UNHEALTHY` enum with `UNAVAILABLE` for consistency
- Fixed provider health check timeouts
- Added proper error handling for latency recording

### ![Removed](https://img.shields.io/badge/-Removed-critical?style=flat-square)

- Demo files (council_example.py)
- Unnecessary documentation (implementation details)
- Redundant markdown files

### ![Security](https://img.shields.io/badge/-Security-yellow?style=flat-square)

- Added pip-audit dependency vulnerability scanning
- shell=True regression check (P0-2)
- asyncio.run() count validation (P0-1)
- Architecture boundary enforcement
- Pre-commit hooks for local security

## [0.5.0-beta] — 2026-06-07

### ![Added](https://img.shields.io/badge/-Added-success?style=flat-square)

- Google Gemini provider (2.0 Flash, 1.5 Pro, 1.5 Flash, 2.0 Flash Thinking)
- Together AI provider (Llama 3.3 70B, Qwen 2.5 Coder 32B, DeepSeek R1)
- Fireworks AI provider (DeepSeek R1, Qwen 2.5 Coder, Mixtral 8x22B)
- /councilmodel command — assign specific models to specific council roles
- /pull command — download Ollama models interactively from within the REPL
- /delete command — remove locally installed Ollama models
- Project type auto-detection (FastAPI, Django, Flask, React, Next.js, Rust, Go, Java Spring, .NET, Flutter) with framework-specific context
- ProjectTypeDetector writes .velune/project_profile.json on init
- System prompt injection based on detected project type
- Model pull progress bar with live streaming status
- Council role assignments persist to .velune/council_roles.json
- ModeAwareModelSelector for /optimus and /godly auto-model selection
- `/optimus` and `/godly` session-wide REPL modes with `ModeManager`, `ModeConfig`, and `ModeAwareModelSelector` (`velune/cli/modes.py`, `velune/cli/model_selector.py`)
- Slash command Tab-autocomplete (`velune/cli/autocomplete.py`) with `/model <id>` completion
- Rich startup banner showing hardware tier, GPU, providers, and active model (`velune/cli/banner.py`)
- Security audit script (`scripts/security_audit.py`) — 6 checks, exit 0 required in CI
- `RateLimiter` token bucket and `DEFAULT_HOST`/`MAX_REQUEST_BYTES` constants added to the MCP server (`velune/mcp/server.py`)
- `DEFAULT_VELUNEIGNORE` expanded: `*.crt`, `id_rsa`, `id_dsa`, `id_ed25519`, `id_ecdsa`, `.netrc`, `.npmrc`, `.pypirc`, `.aws/`, `credentials.json`, `service-account.json`
- Full GitHub Actions CI/CD pipeline: lint + type check, 2×2 test matrix (Python 3.11/3.12 × Ubuntu/macOS), security audit job, build + `twine check`, Codecov upload
- Automated release workflow: tag-to-PyPI via OIDC trusted publishing, CHANGELOG-based GitHub Release notes, pre-release detection from tag suffix
- `scripts/extract_changelog.py` — parses CHANGELOG.md for a version section
- `docs/releasing.md` — step-by-step release checklist
- `docs/mcp.md` — MCP integration guide with all 21 real tool names
- `CONTRIBUTING.md` — developer how-to: adding providers, slash commands, council agents
- `README.md` rewritten — quickstart, hardware table, provider table, architecture tree, session modes, MCP section, Windows section
- `WINDOWS.md` — complete 10-section WSL2 setup guide with GPU passthrough
- BYOK (Bring Your Own Key) provider system: xAI, Google Gemini, Groq, OpenRouter
- OS keyring integration via `keyring` library (`velune/providers/keystore.py`)
- `LocalModelResolver` for filesystem GGUF discovery across 9 well-known paths
- Persistent model-path cache (`velune/providers/local_paths.py`)
- `is_running()` classmethods on `OllamaDiscovery` and `LMStudioDiscovery` for 2-second reachability checks before discovery
- `ModelDiscoveryScanner._collect()` helper — per-discoverer error isolation
- Summary log line after each full scan: `Local: N GGUF, N Ollama, N LM Studio | Cloud: N models`
- Cloud discoverer key-gating: cloud providers skip network calls when no key is set
- OpenRouter 1-hour disk cache for model lists
- GitHub CI workflow (`ci.yml`) with lint, test (Python 3.11 / 3.12), and build jobs
- GitHub Release workflow (`release.yml`) with PyPI trusted publishing and CHANGELOG excerpt
- GitHub issue templates (bug report, feature request)
- `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1)

### ![Security](https://img.shields.io/badge/-Security-yellow?style=flat-square)

- All provider adapters and discovery modules now use `keystore.get_key()` instead of bare `os.getenv()` for API key retrieval (`adapters/anthropic.py`, `adapters/openai.py`, `adapters/huggingface.py`, `discovery/anthropic.py`, `discovery/openai.py`, `cli/commands/doctor.py`)
- `tests/test_security.py` — 6 security property tests covering shell injection, API key bypass, SSRF blocking, veluneignore coverage, and rate limiting

### ![Changed](https://img.shields.io/badge/-Changed-blue?style=flat-square)

- `GGUFDiscovery.discover()` now delegates to `LocalModelResolver` instead of
  a bare `rglob` — depth-limited (5 levels), capped at 100k files per root,
  deduplicated
- `LlamaCppProvider._resolve_model_path()` now checks persistent cache →
  `LocalModelResolver` → interactive prompt before raising `FileNotFoundError`
- `LlamaCppProvider.list_models()` simplified — removed `search_paths` mutation
- `pyproject.toml` license classifier corrected to Apache Software License
- `SECURITY.md` and `CONTRIBUTING.md` consolidated (removed duplicate sections)
- `.gitignore` expanded with `.benchmarks/`, `.claude/`, secret file patterns

### ![Fixed](https://img.shields.io/badge/-Fixed-informational?style=flat-square)

- `CONTRIBUTING.md` footer appeared three times — reduced to one
- `README.md` referenced MIT License — corrected to Apache-2.0
- `pyproject.toml` `[tool.ruff.lint]` section was at wrong TOML level

---

## [0.1.0] - 2026-06-05

### ![Added](https://img.shields.io/badge/-Added-success?style=flat-square)

- Initial public release
- Typer CLI with `ask`, `run`, `workspace`, `doctor`, `models`, `chat` subcommands
- LangGraph council orchestrator (Planner → Coder → Reviewer → Synthesizer)
- Repository cognition core: tree-sitter AST parsing, BM25, Qdrant vector store,
  Graphiti memory graph
- Provider adapters: Ollama, LM Studio, llama.cpp, OpenAI, Anthropic, HuggingFace
- `SubprocessSandbox` with write-path allowlists, time limits, and SSRF suppression
- Hybrid retriever (BM25 + Qdrant) with `asyncio`-safe sync fallback
- `velune doctor check` — GPU, VRAM, provider, grammar diagnostics
- `ModelDiscoveryScanner` — parallel async discovery across all providers
- `CapabilityClassifier` and `CapabilityBenchmark` for empirical model profiling
- Git-backed transactional execution with automatic rollback on failure
- Cognitive firewall: prompt-injection detection and HTML sanitization
- Security sandbox: workspace write guards, network hygiene, secret scrubbing
- Full pytest suite: unit, integration, async, and benchmark tests

[Unreleased]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.14...HEAD
[0.9.14]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.13...v0.9.14
[0.9.13]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.12...v0.9.13
[0.9.12]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.11...v0.9.12
[0.9.11]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.10...v0.9.11
[0.9.10]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.9...v0.9.10
[0.9.9]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.8...v0.9.9
[0.9.8]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.7...v0.9.8
[0.9.7]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.6...v0.9.7
[0.9.6]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.5...v0.9.6
[0.9.5]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.4...v0.9.5
[0.9.4]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.3.5...v0.9.4
[0.9.3-beta.1]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.2...v0.9.3-beta.1
[0.9.2]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/Surya-Hariharan/Velune-CLI/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/Surya-Hariharan/Velune-CLI/releases/tag/v0.9.0
[0.1.0]: https://github.com/Surya-Hariharan/Velune-CLI/releases/tag/v0.1.0
