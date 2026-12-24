# velune recover

*Bring back a session after a crash.*

```text
velune recover [session-id] [options]
```

## What it does

Finds conversations that were cut off by a crash or a closed window, and saves them as normal sessions.

## Options

| Option | Meaning |
| --- | --- |
| `--all`, `-a` | Recover every session found |
| `--all-workspaces` | Include sessions of other projects |
| `--discard <value>` | Delete one unsaved session, by its id |

## Examples

```bash
velune recover                  # see what can be recovered
velune recover --all            # recover everything
velune recover --discard 3f2a   # delete one you do not need
```

## Related

[/recover](../slash-commands/recover.md) · [velune session](session.md)
