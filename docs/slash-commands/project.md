# /project

*Open, inspect or index project workspaces.*

| | |
| --- | --- |
| **Usage** | `/project [open <path>\|close\|status\|list\|add <path>\|index [profile]\|<name\|path>]` |
| **Aliases** | `/proj`, `/workspace` |
| **Category** | [Projects](overview.md#projects) |

## What it does

Use `/project index` to build the index. Add `quick`, `standard`, `deep`, `rebuild`, `cancel` or `status` to control indexing.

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
- Opening a project does not index it. Run `/project index` when you want that.
- `/project close` moves to your home folder.
- A folder you open for the first time asks whether you trust it.

## Related

[/project index](index.md) · [/resume](resume.md) · [Projects in the terminal](../terminal-commands/project.md)
