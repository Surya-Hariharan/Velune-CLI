# Backup and recovery

*Save your data, move it to another computer and recover after a crash.*

## Which command to use

| Situation | Command |
| --- | --- |
| Before deleting data or updating | `velune backup` |
| Moving to another computer | `velune backup --with-secrets`, then `velune restore` there |
| A session ended suddenly | `velune recover`, or `/recover` |
| Undo the last file changes | `/rewind` |

## Back up

```bash
velune backup -o ~/velune.tar.gz
```

The archive holds sessions, settings, the list of providers, memories and trusted folders. API keys are left out. Add `--with-secrets` to include them, encrypted with a passphrase. Velune does not store the passphrase, so without it the keys are lost.

An archive contains your conversations. Keep it somewhere private.

## Restore

```bash
velune restore ~/velune.tar.gz --dry-run   # look first
velune restore ~/velune.tar.gz             # add what is missing
```

Existing data is kept unless you add `--overwrite`.

Restore only archives you made yourself. An archive contains the list of trusted folders, and a trusted project may start programs.

## Recover a session

Velune saves the conversation as you go. After a crash, the next start tells you there is a session to recover. `velune recover` lists what it found, and `velune recover --all` saves everything as normal sessions.

## Related

[velune backup](../terminal-commands/backup.md) · [velune restore](../terminal-commands/restore.md) · [velune recover](../terminal-commands/recover.md) · [Data on your computer](data-inventory.md)
