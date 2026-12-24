<div align="center">

<img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-hero.svg" alt="Velune CLI: a faceted three-dimensional V symbol with five agent nodes (Explorer, Implementer, Tester, Reviewer, Planner) converging on it" width="100%">

<h1>Velune CLI</h1>

<h3>Your models. Your machine. Your approval.</h3>

<p>An open-source, local-first AI engineer for your terminal.</p>

<p><a href="https://velune-cli.vercel.app/"><strong>Visit the website →</strong></a></p>

<p>
<a href="https://pypi.org/project/velune-cli/"><img alt="PyPI version" src="https://img.shields.io/pypi/v/velune-cli"></a>
<a href="https://pypi.org/project/velune-cli/"><img alt="Python versions" src="https://img.shields.io/pypi/pyversions/velune-cli"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/actions/workflows/ci.yml"><img alt="CI status" src="https://img.shields.io/github/actions/workflow/status/Surya-Hariharan/Velune-CLI/ci.yml?branch=main&label=CI"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI"><img alt="GitHub stars" src="https://img.shields.io/github/stars/Surya-Hariharan/Velune-CLI?style=flat"></a>
</p>

<p>
<img alt="Status: beta" src="https://img.shields.io/badge/status-beta-orange">
<img alt="Local-first" src="https://img.shields.io/badge/local--first-yes-brightgreen">
<img alt="No analytics" src="https://img.shields.io/badge/analytics-none-brightgreen">
<img alt="MCP client and server" src="https://img.shields.io/badge/MCP-client%20%2B%20server-blueviolet">
<img alt="Tested on Windows, macOS and Linux" src="https://img.shields.io/badge/CI-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey">
</p>

</div>

---

Velune reads your project, answers questions about it, edits files and runs commands. You choose the model: one running
on your own computer, or a cloud provider you already use. By default, nothing changes until you approve it.

```text
/plan add input validation to signup     Velune investigates and writes a plan. No file is touched.
approve                                  It carries out the plan. You see every diff first.
/diff                                    See exactly what changed.
/rewind                                  Don't like it? Undo the agent's last turn.
```

## Install

**macOS, Linux, WSL**

```bash
curl -fsSL https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/scripts/install.sh | sh
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/scripts/install.ps1 | iex
```

You don't need Python first; the installer takes care of it. If you already use `pipx` or `uv`, run
`pipx install velune-cli` or `uv tool install velune-cli` instead.

## Start

Pick a model, then run `velune` inside your project.

**On your own computer**, with [Ollama](https://ollama.com). Your code is not sent to any AI provider:

```bash
ollama pull qwen2.5-coder:7b
cd your-project
velune init
velune
```

**In the cloud**, for example with Groq's free tier:

```bash
cd your-project
velune init --provider groq
velune setup          # paste your API key; it is stored encrypted
velune
```

Then type what you want, in plain words. These are worth knowing on day one:

| Type | What it does |
| --- | --- |
| `/connect` | Add a provider or find the models on your computer |
| `/model` | Switch models |
| `/plan`, `/manual`, `/auto` | Choose how much Velune may do without asking |
| `/review` | Review your uncommitted changes |
| `/help` | See everything else |

It works in scripts too: `git diff | velune ask "review this"`.

## Five fair questions

AI can write code. The real question is whether you let it near the codebase that pays your bills.

<div align="center">
<img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-questions.svg" alt="Five questions teams ask before letting AI touch a codebase, with Velune's answer to each: where your code goes, who checks the answer, what it may change, which models you can use, and whether it knows your project" width="100%">
</div>

Every answer points to something in this repository, so you can check it yourself.

## What you get

- 🔒 **Your code stays yours.** With a local model, prompts and code stay on your machine. Velune collects no analytics
  in either case ([details](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/SECURITY.md#zero-telemetry)).
- 🛡️ **You hold the leash.** Velune asks before every change by default, shows the diff, and can undo its last turn.
- 📚 **It knows your project.** Velune indexes your code and remembers past sessions. It also follows the instructions in
  `VELUNE.md`, `AGENTS.md` or `CLAUDE.md`.
- 🧠 **A team when you want one.** `velune run` picks a skill (coding, planning, review or research) and up to five agents.
  Ordinary chat uses one model.
- 🔌 **It connects to your tools.** Use MCP servers, plugins and hooks, and connect to Docker, databases and
  HTTP APIs.

### You decide what it may do

Manual mode is the default. Plan mode changes nothing until you approve the plan. Auto mode makes ordinary changes by
itself and asks before high-risk commands. Its file tools refuse to change anything outside your project.

<div align="center">
<img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-permissions.svg" alt="A matrix of the Manual, Plan and Auto execution modes against reads, ordinary changes, high-risk changes and changes outside the workspace, showing what is allowed, asked or refused. Manual is the default" width="100%">
</div>

### A team for the harder tasks

A team improves your odds of a good answer but doesn't promise one, and it makes more model calls than ordinary chat.
Read your diffs.

<div align="center">
<img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-swarm.svg" alt="The four built-in council skills and their stages. Coding: explorer, then implementer and tester together, then reviewer. Planning: analyst, architect, critic, planner. Review: mapper, then correctness and security together, then lead. Research: researcher, then writer. Six permission profiles decide what a team may do" width="100%">
</div>

### Use the models and tools you already have

<div align="center">
<img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-connect.svg" alt="Velune CLI at the centre, connecting to 19 model providers (5 local and 14 cloud), to opt-in application integrations (Docker, HTTP APIs, PostgreSQL, MySQL and MariaDB, Supabase, background processes), to MCP as both server and client, and to plugins, hooks and custom slash commands" width="100%">
</div>

## The numbers

These are counted from the code. A test recounts them on every CI run and fails if they are wrong.

<div align="center">
<img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-numbers.svg" alt="Counted from the repository: 19 provider adapters, 51 slash commands in 12 categories, 3 kinds of memory, 4 council skills with 6 permission profiles, 3 operating systems by 5 Python versions in CI, and 0 analytics services" width="100%">
</div>

## Know the limits

- **Velune is in beta.** Things change between releases.
- **Commands run on your computer, not in a sandbox.** Velune checks each one and asks before risky ones, but any
  command that runs has your permissions. A Docker sandbox is available if you turn it on.
- **Models make mistakes,** and smaller local models make more of them. Review changes before you commit them.

[SECURITY.md](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/SECURITY.md#known-limitations-and-accepted-risks) has the full list.

## If something goes wrong

Start with `velune doctor`. It checks your setup and tells you what to fix.

**"velune" is not recognized, or command not found?** The install worked, but your terminal can't find the command.
Open a new terminal first. If that doesn't help, do the step that matches how you installed Velune, then open another
new terminal:

| Installed with | What to do |
| --- | --- |
| The installer above | Run it again; it repairs your `PATH` |
| `uv` | `uv tool update-shell` |
| `pipx` | `pipx ensurepath` |
| `pip` | `python -m velune doctor --fix` |

**Updating?** Velune tells you when a release is out and can install it after you quit. To update by hand, close every
Velune window, then run `velune update` or the installer again.

The [installation guide](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/getting-started/installation.md) covers other install problems.

## Learn more

- [Getting started](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/getting-started/overview.md): install Velune and start your first session
- [User guide](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/user-guide/overview.md): how to work with Velune day to day
- [Slash commands](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/slash-commands/overview.md): one page for every command
- [Terminal commands](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/terminal-commands/overview.md): `velune run`, `velune doctor` and the others
- [Configuration](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/configuration/overview.md): providers, settings and local models
- [Safety and data](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/safety-and-data/overview.md): permissions, privacy and backups
- [Integrations](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/integrations/overview.md): MCP, Docker, databases and HTTP
- [Extending](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/extending/overview.md): hooks, plugins, skills and your own commands
- [Project](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/project/overview.md): how Velune works, its history and how to help
- [Security](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/SECURITY.md): what is protected, and what isn't
- [Changelog](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/CHANGELOG.md): what's new

## Join in

Velune has one maintainer and open doors. [Open an issue](https://github.com/Surya-Hariharan/Velune-CLI/issues/new/choose) or read
[how to contribute](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/CONTRIBUTING.md). Please
[report vulnerabilities privately](https://github.com/Surya-Hariharan/Velune-CLI/security/advisories/new), never in a public issue.

---

<div align="center">

Licensed under [Apache 2.0](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/LICENSE). Copyright 2026 Surya HA.
Third-party names belong to their owners and identify services Velune can connect to.
See [NOTICE](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/NOTICE),
[AUTHORS](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/AUTHORS.md) and the
[Code of Conduct](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/CODE_OF_CONDUCT.md).

</div>
