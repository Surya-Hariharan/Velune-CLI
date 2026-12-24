# /issue

*Fetch a GitHub/GitLab issue and inject it as conversation context.*

| | |
| --- | --- |
| **Usage** | `/issue <number>` |
| **Aliases** | `/gh-issue`, `/gl-issue` |
| **Category** | [Git](overview.md#git) |

## What it does

Reads an issue from GitHub or GitLab and adds it to the conversation, so you can ask Velune to work on it.

## Examples

```text
/issue 42                            # add issue 42
fix the bug described in the issue   # then ask
```

## Good to know

- The issue's text is written by other people. Read it before you let Velune act on it.
- The screen shows the first 2,000 characters.

## Related

[/pr](pr.md) · [/plan](plan.md)
