# velune restore

*Bring back data from a backup.*

```text
velune restore <archive> [options]
```

## What it does

Restores an archive made by `velune backup`, on the same computer or another one.

## Options

| Option | Meaning |
| --- | --- |
| `--include <value>`, `-i` | Restore only these parts, separated by commas: `sessions`, `config`, `providers`, `memory`, `trust` |
| `--overwrite` | Replace data that already exists |
| `--dry-run` | Show what would be restored, change nothing |
| `--yes`, `-y` | Do not ask |

## Examples

```bash
velune restore backup.tar.gz --dry-run   # look first
velune restore backup.tar.gz             # restore what is missing
```

## Good to know

- Restore only archives you made yourself. They contain the list of trusted folders.

## Related

[velune backup](backup.md) · [Backup and recovery](../safety-and-data/backup-and-recovery.md)
