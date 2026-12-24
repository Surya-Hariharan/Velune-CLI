# /project

*Open, close, or inspect project workspaces (no indexing).*

| | |
| --- | --- |
| **Usage** | `/project [open <path>\|close\|status\|list\|add <path>\|<name\|path>]` |
| **Aliases** | `/proj`, `/workspace` |
| **Category** | [Projects](overview.md#projects) |

## What it does

Opens, closes and remembers project folders without restarting Velune. Each project has its own index, memories and MCP settings.

With nothing after it, the command opens a picker of known projects.

## Options

| Type | Result |
| --- | --- |
| `/project open <path>` | Open a project folder |
| `/project close` | Close the current project |
| `/project status` | Show the current project |
| `/project list` | List known projects |
| `/project add <path>` | Remember a project folder |

## Examples

```text
/project                    # pick from known projects
/project open ~/myproject   # open a folder
/project add ~/other        # remember a folder without opening it
/project close              # leave the project
```

## Good to know

- `/project <name or path>` switches directly.
- Opening a project does not index it. Run `/index` when you want that.
- `/project close` moves to your home folder.
- A folder you open for the first time asks whether you trust it.

## Related

[/index](index.md) · [/session](session.md) · [Projects in the terminal](../terminal-commands/project.md)
