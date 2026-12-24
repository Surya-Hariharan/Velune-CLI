# /retry

*Regenerate the last response, optionally on a different model.*

| | |
| --- | --- |
| **Usage** | `/retry [model]` |
| **Aliases** | None |
| **Category** | [AI](overview.md#ai) |

## What it does

Removes the last answer and asks the same question again, on another model if you name one.

## Examples

```text
/retry          # try again
/retry gpt-4o   # ask another model once
```

## Good to know

- Another model is used for that answer only. Your active model stays the same.
- Files changed by the first answer stay changed. Run `/rewind` first to undo them.

## Related

[/rewind](rewind.md) · [/model](model.md) · [/fork](fork.md)
