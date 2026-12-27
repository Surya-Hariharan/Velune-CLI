# Data on your computer

*Where Velune keeps things, and how to delete them.*

## The three places

| Place | Location |
| --- | --- |
| Home | `~/.velune` |
| Settings | Your system's settings folder for apps, under `Velune` |
| Data | Windows: `%LOCALAPPDATA%\Velune`. macOS: `~/Library/Application Support/Velune`. Linux: `~/.local/share/velune`. `VELUNE_DATA_HOME` changes it |

A project also has its own `.velune` folder, with plans and small files.

## Categories

`velune purge-data` deletes by category. Nothing is chosen for you.

| Category | What it holds | Where | Your own content |
| --- | --- | --- | --- |
| `cache` | A copy of the model list, rebuilt when needed | Home | No |
| `logs` | Old logs and crash reports | Home | May contain folder names |
| `state` | Prompt history, favorites, the last model | Home | Your prompts |
| `config` | `velune.toml`, projects, hooks, local models | Home | Your settings |
| `sessions` | Saved conversations | Home | **Yes** |
| `skills` | Your commands, plugins and skills | Home | **Yes** |
| `credentials` | Encrypted API keys, and the key that unlocks them | Settings | **Secret** |
| `memory` | Memories and recorded sessions of every project | Data | **Yes** |

## Deleting

```bash
velune backup                                    # keep a copy first
velune purge-data                                # see what there is
velune purge-data -c cache -c logs --execute     # delete two categories
```

Velune asks you to type `delete my velune data`. Anything else cancels. Close other Velune windows first, because Windows cannot delete files that are open.

Deleted data cannot be brought back.

> **For scripts:** `--confirm-phrase` deletes without asking. The phrase is public, so this is not the same as an interactive confirmation. Do not use it in unattended jobs, and do not let an AI agent run it without a person looking.

To delete single things instead, use `/memory forget`, `velune session delete` or `velune provider remove`.

## Not covered by `purge-data`

Delete these by hand if you want them gone.

| Place | Files |
| --- | --- |
| Home | `permissions/` (your permission profiles), `telemetry/usage.db` (usage numbers), `logs/terminal.log`, `hardware.json`, `model_locations.json`, `model_paths.json`, `openrouter_models_cache.json`, `disconnected/` (settings of models and services you disconnected) |
| Data | `trusted_dirs.json`, `velune_cognitive_core.db`, `lifecycle/`, and in each project's folder `runs/`, `trace.jsonl` and `docker-ownership.json` |
| Data | `engine/` (the settings and model list of the Velune engine, and a separately installed engine server) |
| System password store | One entry: the key that unlocks your saved API keys |
| Your projects | The `.velune` folder in each |

## Related

[velune purge-data](../terminal-commands/purge-data.md) · [Backup and recovery](backup-and-recovery.md) · [Updating and removing](../getting-started/updating-and-removing.md)
