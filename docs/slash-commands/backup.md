# /backup

*Snapshot all Velune state (sessions, config, providers, memory, trust).*

| | |
| --- | --- |
| **Usage** | `/backup [path] [--include a,b] [--with-secrets]` |
| **Aliases** | None |
| **Category** | [System](overview.md#system) |

## What it does

Saves Velune's data to one archive: sessions, configuration, providers, memories and the list of trusted folders.

## Options

| Type | Result |
| --- | --- |
| `/backup [path]` | Save to a file. Without a path: `velune-backup-YYYYMMDD.tar.gz` in the current folder |
| `--include a,b` | Save only some parts: `sessions`, `config`, `providers`, `memory`, `trust` |
| `--with-secrets` | Also save API keys, encrypted with a passphrase you choose |

## Examples

```text
/backup                             # save everything except keys
/backup --include sessions,memory   # save two parts
/backup --with-secrets              # include keys
```

## Good to know

- API keys are left out unless you add `--with-secrets`.
- The passphrase is not stored anywhere. If you lose it, the keys in that archive are lost.
- The archive holds your conversations. Keep it somewhere private.

## Related

[/restore](restore.md) · [/recover](recover.md) · [Backup and recovery](../safety-and-data/backup-and-recovery.md)
