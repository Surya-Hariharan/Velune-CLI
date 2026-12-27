# Execution modes

*Choose how much Velune may do without asking.*

## The three modes

| Mode | Command | What happens |
| --- | --- | --- |
| **Manual** (default) | `/permissions manual` | Reads freely and asks before every change. Related changes are listed together and approved with one answer |
| **Plan** | `/plan [task]` | Writes a plan and changes none of your files. You decide what happens to the plan |
| **Auto** | `/permissions auto` | Changes files and runs commands inside the project without asking, until the task is done |

Shift+Tab switches between them. To start in a mode, use `velune --mode plan`, or set it for good:

```toml
[execution]
mode = "plan"
```

## Which one to use

- **Manual** while you get to know Velune, or in code you care about.
- **Plan** for large or risky work, so you agree on the approach first.
- **Auto** for clear tasks in a project with tests and version control. Commit first.

## What is decided in each mode

| | Manual | Plan | Auto |
| --- | --- | --- | --- |
| Read files in the project | allowed | allowed | allowed |
| Change files, run commands that change things | asks | refused | allowed |
| Risky operations | asks | refused | asks |
| Read something outside the project | asks | asks | asks |
| Fetch a web page | asks | asks | allowed |
| Change something outside the project | asks | refused | refused |
| Read or change secrets, such as `.env` or keys | asks | reading asks, changing is refused | asks |
| `sudo`, formatting a disk and similar | refused | refused | refused |

Risky operations include `git reset --hard`, `git clean`, a force-push, deleting whole folders, installing software for the whole system, deploying and publishing.

Velune checks these rules in its own code, for every action. They do not depend on the model behaving well. `velune logs --type permission` shows each decision.

## Working with a plan

1. Type `/plan add rate limiting to the login endpoint`.
2. Velune reads the code and saves a plan in `.velune/plans/`: goal, findings, changes, files, risks, how to undo it and the order of work.
3. Choose to keep it, run it, revise it or discard it. You can ask for changes as often as you like.
4. When you approve, Velune carries it out. It changes the files the plan names and runs ordinary commands without asking. Other files and risky actions ask again.

Later, reply "approve", "yes" or "go ahead" in Plan mode to run a plan you kept. Ctrl+C, an error or leaving Plan mode pauses a running plan, and it needs a new approval.

## Speed and depth are separate

`/effort fast`, `/effort normal` and `/effort max` change the model and how much context is used. They do not change what Velune may do. See [/effort](../slash-commands/effort.md).

## Related

[/permissions](../slash-commands/permissions.md) · [/plan](../slash-commands/plan.md) · [Permissions and safety](../safety-and-data/permissions.md)
