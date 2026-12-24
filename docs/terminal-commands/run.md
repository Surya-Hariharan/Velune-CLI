# velune run

*Give a task to a team of agents.*

```text
velune run [task] [options]
```

## What it does

Plans a task and carries it out with a team of agents. Each change needs your approval, unless you use `--force`.

Velune picks a skill and a permission profile that suit the task. Name them yourself with `--skill` and `--permission`.

## Options

| Option | Meaning |
| --- | --- |
| `--dry-run`, `-d` | Plan and answer, but change nothing |
| `--force`, `-f` | Allow changes without asking (Auto mode) |
| `--yes`, `-y` | Do not ask about cost |
| `--skill <value>` | Use this skill |
| `--permission <value>` | Use this permission profile |

## Examples

```bash
velune run "add input validation to signup"        # do a task
velune run --dry-run "split utils.py"              # see the plan, change nothing
velune run --skill review "check the login code"   # choose the skill
cat task.md | velune run -                         # read the task from a file
```

## Good to know

- With piped input nobody can approve changes, so they are refused unless you add `--force`.
- A team makes several model calls. For one short question, use `velune ask`.
- Time, call and token limits are in the `[swarm]` section of `velune.toml`.
- In a later chat session, `/skills` lists the skills and profiles.

## Related

[velune ask](ask.md) · [/skills](../slash-commands/skills.md) · [Working with agent teams](../user-guide/agent-teams.md)
