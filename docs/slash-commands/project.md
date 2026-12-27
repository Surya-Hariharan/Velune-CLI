# /project

*Open, inspect or index project workspaces.*

| | |
| --- | --- |
| **Usage** | `/project [open <path>\|close\|status\|list\|add <path>\|index [profile]\|<name\|path>]` |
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
| `/project index quick` | Read only files such as `package.json`. Takes seconds |
| `/project index standard` | Index all symbols. The same as `/project index` |
| `/project index deep` | Index symbols, imports and relationships. Slowest, best for refactors. `rebuild` does the same |
| `/project index status` | Show progress and how fresh the index is |
| `/project index cancel` | Stop a running index |

## Examples

```text
/project                    # pick from known projects
/project open ~/myproject   # open a folder
/project add ~/other        # remember a folder without opening it
/project index              # index the code
/project close              # leave the project
```

## Good to know

- `/project <name or path>` switches directly.
- `/project open` does not index the folder. Run `/project index` when you want that.
- Velune shows how many files it found and asks before it starts to index. A model must be set up first.
- Your home folder and drive roots cannot be indexed. Files listed in `.veluneignore` are skipped.
- `/project close` moves to your home folder.
- A folder you open for the first time asks whether you trust it.

## Related

[/resume](resume.md) · [Projects and indexing](../user-guide/projects-and-indexing.md) · [velune project](../terminal-commands/project.md)
