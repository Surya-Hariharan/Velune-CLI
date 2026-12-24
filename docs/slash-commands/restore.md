# /restore

*Restore Velune state from a backup archive.*

| | |
| --- | --- |
| **Usage** | `/restore <archive> [--include a,b] [--overwrite] [--dry-run]` |
| **Aliases** | None |
| **Category** | [System](overview.md#system) |

## What it does

Brings back data from an archive made by `/backup`. Velune asks before it changes anything.

## Options

| Type | Result |
| --- | --- |
| `/restore <archive>` | Restore what is missing |
| `--dry-run` | Only show what would be restored |
| `--include a,b` | Restore only some parts: `sessions`, `config`, `providers`, `memory`, `trust` |
| `--overwrite` | Replace data that already exists |

## Examples

```text
/restore backup.tar.gz --dry-run          # look first
/restore backup.tar.gz                    # restore
/restore backup.tar.gz --include memory   # only memories
```

## Good to know

- Restore only archives you made yourself. An archive carries the list of trusted folders.

## Related

[/backup](backup.md) · [/recover](recover.md)
