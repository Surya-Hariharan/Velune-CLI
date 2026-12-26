# velune logs

*See what Velune did.*

```text
velune logs [options]
```

## What it does

Shows recorded events: model calls, tool calls, permission decisions and errors.

The older `velune logs live` spelling also works. Use `--type` to filter followed events.

## Commands

| Command | Result |
| --- | --- |
| [`velune logs --follow`](#velune-logs---follow) | Shows new events as they happen, from another running session. Ctrl+C stops it |

## Options

| Option | Meaning |
| --- | --- |
| `--limit <value>`, `-n` | Show at most this many events (default: `50`) |
| `--type <value>`, `-t` | Show only event types that contain this word |
| `--run <value>`, `-r` | Show only the events of one run, by its id |

## Examples

```bash
velune logs                     # the last 50 events
velune logs --type permission   # what was allowed or refused
velune logs --follow            # follow along
```

## Options of each command

### velune logs --follow

| Option | Meaning |
| --- | --- |
| `--type <value>`, `-t` | Show only event types that contain this word |

## Related

[/trace](../slash-commands/trace.md) · [velune status](status.md)
