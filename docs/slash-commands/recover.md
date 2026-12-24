# /recover

*Recover an unsaved session left behind by a crash.*

| | |
| --- | --- |
| **Usage** | `/recover [id] [--all]` |
| **Aliases** | None |
| **Category** | [System](overview.md#system) |

## What it does

Brings back a conversation that was cut off by a crash or a closed terminal. Velune saves each turn as you work, so little is lost.

## Options

| Type | Result |
| --- | --- |
| `/recover` | Show unsaved sessions from this project |
| `/recover <id>` | Recover one |
| `--all` | Recover all of them |
| `--all-workspaces` | Include sessions from other projects |

## Examples

```text
/recover         # see what can be recovered
/recover --all   # bring everything back
```

## Good to know

- Sessions you saved or left normally are under `/session` instead.

## Related

[/session](session.md) · [/backup](backup.md)
