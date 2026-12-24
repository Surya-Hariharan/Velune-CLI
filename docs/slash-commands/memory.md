# /memory

*See, add, edit and delete what Velune remembers.*

| | |
| --- | --- |
| **Usage** | `/memory [add <text>\|search <words>\|show <id>\|edit <id>\|forget <id>\|auto <on\|off>\|status]` |
| **Aliases** | `/mem` |
| **Category** | [Memory](overview.md#memory) |

## What it does

Shows and changes what Velune remembers between sessions. With nothing after it, the command opens a browser where you can edit, pin or delete each memory.

## Options

| Type | Result |
| --- | --- |
| `/memory add <text>` | Remember this for the current project. It is used when a prompt is about it |
| `/memory add --user <text>` | Remember for every project |
| `/memory add --pin <text>` | Send with every message. All pinned text together can hold about 600 tokens |
| `/memory search <words>` | Search memories and past sessions |
| `/memory show <id>` | Read one in full |
| `/memory edit <id>` | Change the text, or use `--kind`, `--pin`, `--unpin`, `--user`, `--project` |
| `/memory forget <id>` | Delete one |
| `/memory forget session [id]` | Delete what was recorded in a session (this one without an id) |
| `/memory forget auto` | Delete everything the model saved by itself in this project |
| `/memory forget history --older-than <days>` | Delete older recorded turns |
| `/memory auto on\|off` | Allow or stop the model saving facts by itself |
| `/memory status` | Show what is stored and what is off |

## Examples

```text
/memory add Run the tests with make test             # a project fact
/memory add --user --pin Answer in British English   # a rule for every project
/memory search auth tokens                           # look something up
/memory forget history --older-than 90               # clean up old history
```

## Good to know

- Kinds are `fact` (the default), `preference`, `convention` and `decision`.
- The first characters of an id are enough.
- Text that looks like a password or key is refused.
- The model can save up to 3 facts per turn and 200 per project. Each one is shown with the command that removes it.
- While a cloud model is active, turns you had with a local model are not recalled. Saved memories go to whichever model you use.
- For rules you want to share with your team, use `VELUNE.md`. See `/init`.

## Related

[/context](context.md) · [/init](init.md) · [/compact](compact.md) · [Memory guide](../user-guide/memory.md)
