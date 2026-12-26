# velune project

*Open, index and inspect projects.*

## What it does

Manages the project folders Velune knows. `velune workspace` is the older name and still works.

## Commands

| Command | Result |
| --- | --- |
| [`velune project index [path]`](#velune-project-index) | Builds the code index again, for example after large changes |
| [`velune project status`](#velune-project-status) | Shows the project's structure and index summary |
| [`velune project graph`](#velune-project-graph) | Shows how files depend on each other, the most connected files and import cycles |
| [`velune project tree`](#velune-project-tree) | Shows the folder tree without ignored files |
| `velune project list` | Lists the projects Velune knows |
| [`velune project open <target>`](#velune-project-open) | Remembers a project and shows how to work in it |
| `velune project resume [name]` | Picks up the most recent project and its last session |
| [`velune project explain`](#velune-project-explain) | Describes the project's structure from the index, without calling a model |
| [`velune project forget <name>`](#velune-project-forget) | Removes a project from the list. No files are deleted |

## Examples

```bash
velune project list                    # known projects
velune project graph --focus auth.py   # what depends on this file?
velune project explain                 # a plain summary
```

## Good to know

- `graph`, `status` and `explain` need an index. Create one with `velune init`.

## Options of each command

### velune project index

| Option | Meaning |
| --- | --- |
| `--force`, `-f` | Start over and index everything again |

### velune project status

Use `--freshness` to see index health and file counts without rebuilding the index. The earlier `velune project init` spelling for `velune project index` still works.

| Option | Meaning |
| --- | --- |
| `--path <value>`, `-p` | The project folder (default: the current one) |

### velune project graph

| Option | Meaning |
| --- | --- |
| `--path <value>`, `-p` | The project folder (default: the current one) |
| `--focus <value>`, `-f` | Show only this file's connections. The end of its path is enough |
| `--depth <value>`, `-d` | How far to follow the connections (default: `2`) |
| `--limit <value>`, `-l` | How many of the most connected files to show (default: `15`) |
| `--edge-type <value>` | The connections to show: `imports`, `calls` or `contains` (default: `imports`) |

### velune project tree

| Option | Meaning |
| --- | --- |
| `--path <value>`, `-p` | The project folder (default: the current one) |
| `--depth <value>`, `-d` | How many levels to show (default: `3`) |
| `--all`, `-a` | Include ignored files |
| `--dirs` | Show only folders |

### velune project open

| Option | Meaning |
| --- | --- |
| `--init`, `-i` | Also build the code index |

### velune project explain

| Option | Meaning |
| --- | --- |
| `--path <value>`, `-p` | The project folder (default: the current one) |
| `--json` | Write output that programs can read |

### velune project forget

| Option | Meaning |
| --- | --- |
| `--yes`, `-y` | Do not ask |

## Related

[velune status](status.md) · [/project](../slash-commands/project.md) · [/index](../slash-commands/index.md)
