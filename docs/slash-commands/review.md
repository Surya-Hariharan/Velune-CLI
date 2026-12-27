# /review

*Review your changes with the review council (read-only).*

| | |
| --- | --- |
| **Usage** | `/review [--bg] [branch\|A..B\|path] [-- focus]` |
| **Aliases** | `/code-review` |
| **Category** | [Git](overview.md#git) |

## What it does

Has a team of agents check your changes for bugs, security problems and unclear code. The team only reads. It changes nothing.

## Options

| Type | Result |
| --- | --- |
| `/review` | Review uncommitted changes |
| `/review <branch>` | Review this branch compared with another |
| `/review <A..B>` | Review a range of commits |
| `/review <path>` | Review uncommitted changes in one file or folder |
| `-- <focus>` | Say what to look at |
| `--bg` | Run in the background |

## Examples

```text
/review                          # check before you commit
/review main                     # check the whole branch
/review src/ -- error handling   # one folder, one topic
/review --bg                     # keep working meanwhile
```

## Good to know

- Several model calls are made, so a review costs more than one question.
- Very large changes are cut at 60,000 characters. Review them in parts.
- A review can miss problems. Read the changes yourself too.

## Related

[/diff](diff.md) · [/tasks](tasks.md) · [/skills](skills.md)
