# /trace

*Show recent execution trace events for this workspace.*

| | |
| --- | --- |
| **Usage** | `/trace [limit] [type-filter]` |
| **Aliases** | `/logs` |
| **Category** | [System](overview.md#system) |

## What it does

Shows what Velune did recently in this project: model calls, tool calls, permission decisions and errors.

## Options

| Type | Result |
| --- | --- |
| `/trace` | The last 20 events |
| `/trace <number>` | That many events |
| `/trace <number> <type>` | Only events whose type matches |

## Examples

```text
/trace                # the last 20 events
/trace 50             # look further back
/trace 50 tool_call   # only tool calls
```

## Good to know

- `velune logs live` in the terminal shows events as they happen.

## Related

[/doctor](doctor.md) · [/dashboard](dashboard.md) · [velune logs](../terminal-commands/logs.md)
