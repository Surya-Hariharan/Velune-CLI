# /tasks

*List or cancel background jobs and view the task checklist.*

| | |
| --- | --- |
| **Usage** | `/tasks [task\|cognition\|shell\|todos\|cancel <id>]` |
| **Aliases** | `/jobs`, `/job` |
| **Category** | [AI](overview.md#ai) |

## What it does

Shows work running in the background, such as `/review --bg`, with its status, phase and time.

## Options

| Type | Result |
| --- | --- |
| `/tasks task` | Only task jobs |
| `/tasks cognition` | Only indexing jobs |
| `/tasks shell` | Only shell jobs |
| `/tasks todos` | The checklist the model keeps for work with several steps |
| `/tasks cancel <id>` | Cancel a job |

## Examples

```text
/tasks                 # list all jobs
/tasks cognition       # only one kind
/tasks cancel abc123   # stop a job by its id
```

## Good to know

- The status bar shows `bg:N` while background jobs run.
- The model writes the checklist. It is empty for simple questions and starts again with `/new`.
- Ctrl+C stops the task in front of you. Background jobs keep running until you cancel them.
- A background review only reads and answers. It never changes files or asks questions.

## Related

[/review](review.md) · [/status](status.md) · [/plan](plan.md)
