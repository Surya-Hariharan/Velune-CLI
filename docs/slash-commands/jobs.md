# /jobs

Compatibility alias for [/tasks](tasks.md).

*Show how many background jobs are running, list them, or cancel one.*

| | |
| --- | --- |
| **Usage** | `/jobs [task\|cognition\|shell] [cancel <id>]` |
| **Aliases** | `/job` |
| **Category** | [AI](overview.md#ai) |

## What it does

Shows work running in the background, such as `/review --bg`, with its status, phase and time.

## Options

| Type | Result |
| --- | --- |
| `/jobs task` | Only task jobs |
| `/jobs cognition` | Only indexing jobs |
| `/jobs shell` | Only shell jobs |
| `/jobs cancel <id>` | Cancel a job |

## Examples

```text
/jobs                 # list all jobs
/jobs cognition       # only one kind
/jobs cancel abc123   # stop a job by its id
```

## Good to know

- The status bar shows `bg:N` while background jobs run.
- A background review only reads and answers. It never changes files or asks questions.

## Related

[/review](review.md) · [/dashboard](dashboard.md) · [/stop](stop.md)
