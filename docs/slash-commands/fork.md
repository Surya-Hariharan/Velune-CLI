# /fork

*Branch into a new session seeded from an earlier turn (original is preserved).*

| | |
| --- | --- |
| **Usage** | `/fork [turn]` |
| **Aliases** | `/f` |
| **Category** | [System](overview.md#system) |

## What it does

Copies the start of this conversation into a new session, so you can try another direction. The original is saved and stays as it was.

## Options

| Type | Result |
| --- | --- |
| `/fork` | Copy the whole conversation |
| `/fork <number>` | Copy only the first messages, up to that number |

## Examples

```text
/fork     # branch from here
/fork 4   # branch from the first 4 messages
```

## Good to know

- The number counts messages, not question-and-answer pairs. Your question and the reply are two messages.
- Only the conversation is copied. Files on disk are shared by both sessions.

## Related

[/session](session.md) · [/new](new.md) · [/retry](retry.md)
