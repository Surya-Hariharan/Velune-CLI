# Custom commands

*Make your own slash commands with a small file.*

## Create one

Save this as `~/.velune/commands/deploy.toml`:

```toml
name = "deploy"
description = "Deploy this project to staging"
usage = "/deploy [environment]"
aliases = ["dep"]

[action]
type = "shell"
command = "./scripts/deploy.sh {args}"
```

Restart Velune and type `/deploy staging`.

## Fields

| Field | Meaning |
| --- | --- |
| `name` | The command, without `/`. If you leave it out, the file name is used |
| `description` | Shown in `/help` and the command palette |
| `usage` | How to type it |
| `aliases` | Shorter names |
| `action.type` | `shell` runs a command. `message` shows a text |
| `action.command` | For `shell`. `{args}` becomes what you type after the command |
| `action.message` | For `message` |

A command that sends a prompt to the model is not possible here. Use a [plugin](plugins.md#commands) for that.

## Where to put it

| Folder | Works in |
| --- | --- |
| `~/.velune/commands/` | Every project |
| `.velune/commands/` | That project, once you trust it |

If both have the same name, the project's wins. A built-in command can never be replaced.

## Good to know

- `shell` runs with your rights and without asking. Read the commands of a project before you trust it.
- A command stops after 120 seconds.

## Related

[Plugins](plugins.md) · [Slash commands](../slash-commands/overview.md)
