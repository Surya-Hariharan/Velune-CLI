# /usage

*Show this conversation's tokens, cost, context, requests and tools.*

| | |
| --- | --- |
| **Usage** | `/usage` |
| **Aliases** | `/stats` |
| **Category** | [System](overview.md#system) |

## What it does

Shows what this conversation has used: tokens, estimated cost, how full the context window was, number of requests, model speed and tool calls.

## Examples

```text
/usage   # see usage so far
```

## Good to know

- A `≈` marks a number Velune estimated because the provider reported none.
- Team runs and `/compact` summaries are not included. The counters start again with `/new`.
- `velune usage` in the terminal has the totals of all sessions.

## Related

[/context](context.md) · [/doctor](doctor.md) · [velune usage](../terminal-commands/usage.md)
