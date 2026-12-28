# Terminal commands

*20 primary commands. Run `velune --help --all` for maintenance and older spellings.*

`velune` on its own opens the interactive session. `velune chat --session <id>` opens it with a saved conversation. Every command also explains itself with `--help`. For commands inside a session, see [Slash commands](../slash-commands/overview.md).

## Everyday use

| Command | Purpose |
| --- | --- |
| [`velune run`](run.md) | Give a task to a team of agents |
| [`velune ask`](ask.md) | Ask a question without changing anything |
| [`velune init`](init.md) | Prepare a project for Velune |

## Projects and sessions

| Command | Purpose |
| --- | --- |
| [`velune project`](project.md) | Open, index and inspect projects |
| [`velune session`](session.md) | Find and manage saved conversations |

## Setup and models

| Command | Purpose |
| --- | --- |
| [`velune setup`](setup.md) | Run the setup wizard |
| [`velune models`](models.md) | Find, download and choose models |
| [`velune provider`](provider.md) | Manage providers and their keys |
| [`velune config`](config.md) | Read and change settings |
| [`velune trust`](trust.md) | Choose which folders Velune trusts |

## Monitoring

| Command | Purpose |
| --- | --- |
| [`velune usage`](usage.md) | See tokens and cost over time |
| [`velune doctor`](doctor.md) | Check that everything works |
| [`velune logs`](logs.md) | See what Velune did |

## Integrations

| Command | Purpose |
| --- | --- |
| [`velune mcp`](mcp.md) | Use MCP from the terminal |
| [`velune memory`](memory.md) | Manage what Velune remembers |

## Installation

| Command | Purpose |
| --- | --- |
| [`velune update` / `velune upgrade`](update.md) | Get a newer version |
| [`velune uninstall`](uninstall.md) | Remove the program |

## Recovery

| Command | Purpose |
| --- | --- |
| [`velune backup`](backup.md) | Save Velune's data to a file |
| [`velune restore`](restore.md) | Bring back data from a backup |
| [`velune recover`](recover.md) | Bring back a session after a crash |

## Advanced and compatibility commands

| Command | Purpose |
| --- | --- |
| [`velune repair`](repair.md) | Reinstall the same version |
| [`velune purge-data`](purge-data.md) | Delete Velune's data |
| `velune pipeline trace "<query>"` | Run one code search and show each step. Useful when Velune looks at the wrong files |
| `velune chat` | The same session as plain `velune` |

These older spellings still work:

| Earlier spelling | Use instead |
| --- | --- |
| `velune workspace` | [`velune project`](project.md) |
| `velune project init` | [`velune project index`](project.md#velune-project-index) |
| `velune status` | [`velune project status --freshness`](project.md#velune-project-status) |
| `velune logs live` | [`velune logs --follow`](logs.md) |

## Options for every command

Put these straight after `velune`, for example `velune --workspace ~/app doctor`.

| Option | Meaning |
| --- | --- |
| `--workspace`, `-w` | Work in this folder instead of the current one |
| `--config`, `-c` | Use this configuration file |
| `--verbose`, `-v` | Show detailed messages |
| `--version` | Show the version and stop |
| `--json` | Write output that programs can read |
| `--yes`, `-y` | Start in Auto mode, the same as `--mode auto` |
| `--mode` | Start in `manual`, `plan` or `auto` mode. See [Execution modes](../user-guide/execution-modes.md) |
| `--plain` | Ordinary scrolling output instead of the full-screen view |
| `--install-completion` | Add Tab completion to your shell |
| `--show-completion` | Show the completion script |

## Commands that were replaced

| Old command | Use instead |
| --- | --- |
| `velune health` | `velune provider status` |
| `velune quota` | `velune usage --budget <usd>` |
| `velune onboard` | `velune setup` |
| `velune doctor check` | `velune doctor` |
| `velune doctor network` | `velune provider status` |
| `velune doctor providers` | `velune provider status` |
| `velune logs recent` | `velune logs` |
| `velune models refresh` | `velune models scan` |
| `velune models health` | `velune models benchmark` |
| `velune models scan --probe` | `velune models benchmark` |
| `velune provider test all` | `velune provider status` |
| `velune provider api` | `velune provider inspect <provider>` |
| `velune provider edit` | `velune provider add <provider>` |
| `velune provider backup` | `velune backup --include providers --with-secrets` |
| `velune provider restore` | `velune restore <archive> --include providers` |
