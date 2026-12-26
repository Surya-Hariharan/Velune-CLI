# /skills

*List skills and permission profiles, or create, view, delete or use one.*

| | |
| --- | --- |
| **Usage** | `/skills [create [path or contents]\|view [name]\|delete [name]\|use <name> <task>\|git <push\|pr\|issue>]` |
| **Aliases** | `/skill` |
| **Category** | [AI](overview.md#ai) |

## What it does

Use the built-in Git actions with `/skills git issue 42`, `/skills git pr <title>` or `/skills git push`. The existing Git permission checks still apply.

Shows and manages skills. A skill describes how to do one kind of work and which team of agents does it. The built-in skills are `coding`, `planning`, `review` and `research`.

The list also shows permission profiles, which decide what a team may read, change or run.

## Options

| Type | Result |
| --- | --- |
| `/skills create` | Add a skill: paste its contents or give a file path |
| `/skills view` | Show one skill or permission profile |
| `/skills delete` | Delete one of your skills (asks first) |
| `/skills use <name> <task>` | Run a skill's team on a task |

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

## Related

[/review](review.md) · [/jobs](jobs.md) · [Writing skills](../extending/skills.md)
