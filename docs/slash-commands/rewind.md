# /rewind

*Undo the file changes the agent made in its last turn (skips files changed since).*

| | |
| --- | --- |
| **Usage** | `/rewind` |
| **Aliases** | None |
| **Category** | [Git](overview.md#git) |

## What it does

Undoes the file changes the agent made in its last turn. Edited and deleted files come back, created files are removed and moved files return.

## Examples

```text
/rewind   # undo the last turn's changes
```

## Good to know

- Only the last turn can be undone.
- A file you changed after that turn is left alone, and Velune tells you.
- What commands did, such as installing a package, is not undone.

## Related

[/diff](diff.md) · [Checking and undoing changes](../user-guide/checking-changes.md)
