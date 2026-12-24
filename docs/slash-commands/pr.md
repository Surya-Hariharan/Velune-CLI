# /pr

*Create a pull request / merge request on GitHub or GitLab.*

| | |
| --- | --- |
| **Usage** | `/pr <title> [--base <branch>] [--draft]` |
| **Aliases** | `/pull-request`, `/mr` |
| **Category** | [Git](overview.md#git) |

## What it does

Pushes your branch and opens a pull request on GitHub or a merge request on GitLab.

## Options

| Type | Result |
| --- | --- |
| `/pr <title>` | Open it against the default target, `main` |
| `--base <branch>` | Choose another target |
| `--draft` | Open it as a draft |

## Examples

```text
/pr "Add user auth"      # open one
/pr my-feature --draft   # open a draft
```

## Good to know

- A GitHub or GitLab access token is needed.
- If the push fails, Velune still tries to open the request.

## Related

[/push](push.md) · [/review](review.md) · [/issue](issue.md)
