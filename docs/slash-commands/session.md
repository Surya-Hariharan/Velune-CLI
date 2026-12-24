# /session

*Pick, resume, save, export, import, rename, or search sessions (no args = interactive picker).*

| | |
| --- | --- |
| **Usage** | `/session [list\|resume <id>\|summary <id>\|save\|export\|import <path>\|rename <id> <title>\|search <query>]` |
| **Aliases** | `/s` |
| **Category** | [System](overview.md#system) |

## What it does

Finds and manages saved conversations. With nothing after it, the command opens a list to pick from, with this project's sessions first.

## Options

| Type | Result |
| --- | --- |
| `/session list` | List saved sessions |
| `/session resume <id>` | Resume a session |
| `/session summary <id>` | Summarize a session |
| `/session save` | Save this session |
| `/session export` | Export this session to a file |
| `/session import <path>` | Import a session from a file |
| `/session rename <id> <title>` | Rename a session |
| `/session search <query>` | Search past sessions |

## Examples

```text
/session                                # pick one to resume
/session search login bug               # find by what was said
/session export                         # save as Markdown
/session rename 3f2a "Login refactor"   # give one a clear title
```

## Good to know

- `/session list` shows the last 10 of this project.
- `/session export` writes `velune-session-<id>.md` in the current folder.
- `/session import` reads a conversation saved as JSON.
- `/session summary` asks your model to write the summary, so it uses tokens.

## Related

[/new](new.md) · [/fork](fork.md) · [/recover](recover.md) · [velune session](../terminal-commands/session.md)
