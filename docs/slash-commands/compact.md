# /compact

*Summarize older messages to free context (keeps the latest turns).*

| | |
| --- | --- |
| **Usage** | `/compact [focus]` |
| **Aliases** | None |
| **Category** | [Memory](overview.md#memory) |

## What it does

Replaces older messages with a summary, so a long conversation can go on. The last 6 messages stay word for word.

Add a few words to say what the summary must keep.

## Examples

```text
/compact                                  # shorten the conversation
/compact keep the auth refactor details   # say what matters
```

## Good to know

- Velune does this by itself when the context window is 80% full.
- If the model cannot write the summary within 90 seconds, Velune makes a simpler one itself.

## Related

[/context](context.md) · [/new](new.md) · [/clear](clear.md)
