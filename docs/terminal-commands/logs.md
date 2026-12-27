# velune logs

*See what Velune did.*

```text
velune logs [options]
```

## What it does

Shows recorded events: model calls, tool calls, permission decisions and errors.

## Options

| Option | Meaning |
| --- | --- |
| `--limit <value>`, `-n` | Show at most this many events (default: `50`) |
| `--type <value>`, `-t` | Show only event types that contain this word |
| `--run <value>`, `-r` | Show only the events of one run, by its id |
| `--follow`, `-f` | Show new events as they happen, from another running session. Ctrl+C stops it. Works with `--type`, not with `--run` |

## Examples

```bash
velune logs                     # the last 50 events
velune logs --type permission   # what was allowed or refused
velune logs --follow            # follow along
```

## Related

[/doctor](../slash-commands/doctor.md) · [velune doctor](doctor.md)
