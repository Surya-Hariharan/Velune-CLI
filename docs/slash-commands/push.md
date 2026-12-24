# /push

*Push current branch to remote origin.*

| | |
| --- | --- |
| **Usage** | `/push [--force]` |
| **Aliases** | `/gp` |
| **Category** | [Git](overview.md#git) |

## What it does

Sends the commits on your current branch to the remote named `origin`.

## Options

| Type | Result |
| --- | --- |
| `/push` | Push the branch |
| `/push --force` | Overwrite the remote branch. `-f` does the same |

## Examples

```text
/push   # push your commits
```

## Good to know

- `--force` can delete other people's commits on that branch.
- Only commits are sent. Commit your changes first.

## Related

[/pr](pr.md) · [/diff](diff.md)
