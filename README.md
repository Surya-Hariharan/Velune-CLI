<div align="center">

<a href="https://velune-cli.vercel.app/"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-hero.svg" width="100%" alt="Velune CLI, a local-first coding agent for your terminal. 19 model providers, 35 slash commands, runs on Windows, macOS and Linux, 0 analytics."></a>

<a href="https://velune-cli.vercel.app/"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-website.svg" width="200" alt="View Website"></a>

<a href="https://velune-cli.vercel.app/">velune-cli.vercel.app</a>

<a href="https://pypi.org/project/velune-cli/"><img src="https://img.shields.io/pypi/v/velune-cli?label=PyPI&color=ae94ff&labelColor=252338" alt="Latest version on PyPI"></a>
<a href="https://pypi.org/project/velune-cli/"><img src="https://img.shields.io/pypi/pyversions/velune-cli?color=62d8df&labelColor=252338" alt="Supported Python versions"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/Surya-Hariharan/Velune-CLI/ci.yml?branch=main&label=CI&labelColor=252338" alt="CI on main"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-ffab74?labelColor=252338" alt="Apache 2.0 license"></a>

</div>

**You've got a bug. You've got a deadline. Here's the deal.**

Tell Velune what's broken. It reads your code, writes the fix and runs the tests, right in your terminal. By default, not one file changes until you say yes.

**Your models. Your machine. Your approval.**

## The pitch

<p align="center">
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/slash-commands/plan.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-plan.svg" width="250" alt="Step 1: plan the change with /plan"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/slash-commands/diff.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-diff.svg" width="250" alt="Step 2: inspect the edits with /diff"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/slash-commands/rewind.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-rewind.svg" width="250" alt="Step 3: undo the last turn with /rewind"></a>
</p>

Plan it. Check it. Don't like it? Take the edits back.

<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/user-guide/execution-modes.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-approve.svg" width="100%" alt="Illustration of Manual mode: Velune wants to edit src/signup.py, shows the two lines it would add and asks “Allow this tool call?”"></a>

## Why you'll sign

<p align="center">
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/configuration/providers.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-feature-models.svg" width="250" alt="Local or cloud: run Ollama, or bring a provider key"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/user-guide/execution-modes.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-feature-approval.svg" width="250" alt="You approve: choose Manual, Plan or Auto mode"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/user-guide/memory.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-feature-context.svg" width="250" alt="Knows your repo: a code index and memory"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/user-guide/agent-teams.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-feature-teams.svg" width="250" alt="Agent teams that plan, build and review"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/integrations/overview.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-feature-tools.svg" width="250" alt="Uses your tools: MCP, Docker and databases"></a>
<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/safety-and-data/privacy.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-feature-privacy.svg" width="250" alt="No analytics: nothing is sent to Velune"></a>
</p>

- **Pick any model.** 19 providers, local or cloud. Switch with `/model`.
- **Keep your code home.** Run a local model and there's no API bill, and no AI provider sees your code.
- **Pay us nothing.** Free, open source, zero analytics.

## Close the deal

**macOS, Linux or WSL**

```bash
curl -fsSL https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/scripts/install.sh | sh
```

**Windows PowerShell**

```powershell
irm https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/scripts/install.ps1 | iex
```

No Python needed. Open your project and go:

```bash
cd your-project
velune setup    # choose a local or cloud model
velune
```

Now give it something real:

```text
/plan Find the cause of the failing test and propose the smallest fix.
```

## The fine print

Velune is in beta. Commands run on your computer with your permissions, not in a sandbox, unless you turn on Docker. Cloud models see the prompts and code you send them. Models make mistakes, so commit first. [Read the safety guide](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/safety-and-data/permissions.md).

<div align="center">

<a href="https://github.com/Surya-Hariharan/Velune-CLI/blob/main/CONTRIBUTING.md"><img src="https://raw.githubusercontent.com/Surya-Hariharan/Velune-CLI/main/docs/assets/velune-contribute.svg" width="300" alt="Help build Velune: open the contributing guide"></a>

[Quickstart](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/getting-started/overview.md) · [Commands](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/slash-commands/overview.md) · [Docs](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/docs/user-guide/overview.md) · [Changelog](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/CHANGELOG.md) · [Security](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/SECURITY.md) · [License](https://github.com/Surya-Hariharan/Velune-CLI/blob/main/LICENSE)

</div>
