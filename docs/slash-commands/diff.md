# /diff

*Show the uncommitted changes in the working tree.*

| | |
| --- | --- |
| **Usage** | `/diff` |
| **Aliases** | `/d` |
| **Category** | [Git](overview.md#git) |

## What it does

Shows the changes in your project that are not committed, as `git diff` does.

## Examples

```text
/diff   # see what changed
```

## Good to know

- Only unstaged changes are shown. For staged ones, type `!git diff --staged`.
- New files that git does not track yet are not shown. `!git status` lists them.
- Long output is cut at 8,000 characters.

## Related

[/review](review.md) · [/rewind](rewind.md)
