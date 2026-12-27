# /skills

*List skills and permission profiles, or create, view, delete or use one.*

| | |
| --- | --- |
| **Usage** | `/skills [create [path or contents]\|view [name]\|delete [name]\|use <name> <task>\|git <push\|pr\|issue>]` |
| **Aliases** | `/skill` |
| **Category** | [AI](overview.md#ai) |

## What it does

Shows and manages skills. A skill describes how to do one kind of work and which team of agents does it. The built-in skills are `coding`, `planning`, `review` and `research`.

The list also shows permission profiles, which decide what a team may read, change or run.

## Options

| Type | Result |
| --- | --- |
| `/skills create` | Add a skill: paste its contents or give a file path |
| `/skills view` | Show one skill or permission profile |
| `/skills delete` | Delete one of your skills (asks first) |
| `/skills use <name> <task>` | Run a skill's team on a task |
| `/skills git push [--force]` | Push the current branch to `origin` |
| `/skills git pr <title> [--base <branch>] [--draft]` | Push the branch and open a pull request on GitHub or a merge request on GitLab. The target is `main` unless you give `--base` |
| `/skills git issue <number>` | Read an issue from GitHub or GitLab into the conversation |

## Examples

```text
/skills                                      # list skills and profiles
/skills view coding                          # read one
/skills create ~/notes/house-style.md        # add your own from a file
/skills use house-style tidy up the README   # run one on a task
/skills delete house-style                   # delete one of yours
```

## Good to know

- `/skills create` on its own opens a box where you can paste the text or give a path. From a folder, only its `SKILL.md` is copied.
- Your skills are saved in `~/.velune/skills/`. An existing one is never overwritten.
- Built-in skills cannot be deleted.
- One `/rewind` undoes all the changes a team made.
- `/skills git push` sends commits only, so commit first. `--force` can delete other people's commits on that branch.
- `/skills git pr` needs a GitHub or GitLab access token. If the push fails, it still tries to open the request.
- Other people write the text of an issue. Read it before you let Velune act on it.

## Related

[/review](review.md) · [/tasks](tasks.md) · [Writing skills](../extending/skills.md)
