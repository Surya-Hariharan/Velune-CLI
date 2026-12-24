# /stop

*Cancel the foreground task (Ctrl+C).*

| | |
| --- | --- |
| **Usage** | `/stop` |
| **Aliases** | None |
| **Category** | [Execution](overview.md#execution) |

## What it does

Stops the answer or task that is running now. Ctrl+C does the same.

## Examples

```text
/stop   # stop the current task
```

## Good to know

- Files that were already changed stay changed. Use `/rewind` to undo them.
- Background jobs keep running. Stop one with `/jobs cancel <id>`.

## Related

[/jobs](jobs.md) · [/rewind](rewind.md)
