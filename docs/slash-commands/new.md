# /new

*Start a new conversation session (project memory persists).*

| | |
| --- | --- |
| **Usage** | `/new [title]` |
| **Aliases** | `/fresh` |
| **Category** | [System](overview.md#system) |

## What it does

Starts an empty conversation in the same project. The current conversation is saved first under its own id, so you can go back to it with `/session resume`.

The task checklist, any plan that is waiting, and the token counters start again from zero. Memories, project instructions and the code index stay.

## Examples

```text
/new                         # start fresh
/new "feature exploration"   # start fresh with a title
```

## Good to know

- `/rewind` cannot reach changes made before `/new`. Undo first if you need to.

## Related

[/session](session.md) · [/fork](fork.md) · [/clear](clear.md)
