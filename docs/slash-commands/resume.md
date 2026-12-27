# /resume

*Pick a saved session or resume one by ID.*

| | |
| --- | --- |
| **Usage** | `/resume [id]` |
| **Aliases** | None |
| **Category** | [System](overview.md#system) |

## What it does

Continues a saved conversation. With nothing after it, the command opens a list to pick from, with this project's conversations first.

`/session` has the less common options:

| Type | Result |
| --- | --- |
| `/session list` | List the last 10 conversations of this project |
| `/session search <words>` | Find conversations by what was said |
| `/session summary <id>` | Let your model write a summary. This uses tokens |
| `/session save` | Save this conversation now |
| `/session import <path>` | Add a conversation from a JSON file |
| `/session rename <id> <title>` | Rename another conversation |

## Examples

```text
/resume                     # pick from a list
/resume 3f2a                # continue one by id
/session search login bug   # find one first
```

## Related

[/new](new.md) · [/rename](rename.md) · [/export](export.md) · [velune session](../terminal-commands/session.md)
