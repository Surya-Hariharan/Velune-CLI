# velune memory

*Manage what Velune remembers.*

## What it does

Does the same as `/memory`, from the terminal.

## Commands

| Command | Result |
| --- | --- |
| [`velune memory list`](#velune-memory-list) | Lists memories, or recorded turns with `--history` |
| [`velune memory add <text>`](#velune-memory-add) | Saves a memory |
| `velune memory search <words>` | Searches memories and past sessions |
| `velune memory show <memory-id>` | Shows one memory in full |
| [`velune memory edit <memory-id> [text]`](#velune-memory-edit) | Changes a memory |
| [`velune memory forget <what>`](#velune-memory-forget) | Deletes a memory, a session's turns, automatic memories or old history |
| `velune memory status` | Shows what is stored and what is off |

## Examples

```bash
velune memory add "Run the tests with make test"             # remember for this project
velune memory add --user --pin "Answer in British English"   # for every project, always sent
velune memory forget history --older-than 90                 # clean up
```

## Good to know

- `forget` does not touch saved conversations. Delete those with `velune session delete`.

## Options of each command

### velune memory list

| Option | Meaning |
| --- | --- |
| `--history` | Show recorded turns instead |
| `--session <value>`, `-s` | Show the recorded turns of one session |
| `--limit <value>`, `-l` | With `--history`, how many to show (default: `20`) |

### velune memory add

| Option | Meaning |
| --- | --- |
| `--user` | Remember for every project |
| `--kind <value>` | `fact`, `preference`, `convention` or `decision` (default: `fact`) |
| `--pin` | Send it with every message |

### velune memory edit

| Option | Meaning |
| --- | --- |
| `--kind <value>` | `fact`, `preference`, `convention` or `decision` |
| `--pin`, `--unpin` | Send it with every message, or stop doing so |
| `--user`, `--project` | Use it in every project, or only in this one |

### velune memory forget

| Option | Meaning |
| --- | --- |
| `--session <value>`, `-s` | With `session`, the session's id |
| `--older-than <value>` | With `history`, the age in days |
| `--yes`, `-y` | Do not ask |

## Related

[/memory](../slash-commands/memory.md) · [Memory guide](../user-guide/memory.md)
