# velune backup

*Save Velune's data to a file.*

```text
velune backup [options]
```

## What it does

Saves sessions, settings, providers, memories and trusted folders to one archive. API keys are left out unless you ask for them.

## Options

| Option | Meaning |
| --- | --- |
| `--output <value>`, `-o` | The file to write (default: `velune-backup-YYYYMMDD.tar.gz`) |
| `--include <value>`, `-i` | Save only these parts, separated by commas: `sessions`, `config`, `providers`, `memory`, `trust` |
| `--with-secrets` | Include API keys, encrypted with a passphrase you choose |
| `--no-secrets` | No longer needed: keys are left out by default |

## Examples

```bash
velune backup                      # save to the current folder
velune backup -o ~/velune.tar.gz   # choose the file
velune backup --with-secrets       # include keys, protected by a passphrase
```

## Good to know

- The passphrase is not stored. Without it, the keys in the archive cannot be read.

## Related

[velune restore](restore.md) · [Backup and recovery](../safety-and-data/backup-and-recovery.md)
