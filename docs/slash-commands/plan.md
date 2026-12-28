# /plan

*Plan mode: write a plan to .velune/plans/, change nothing until you approve.*

| | |
| --- | --- |
| **Usage** | `/plan [task \| --status \| --resume [name]]` |
| **Aliases** | None |
| **Category** | [Execution](overview.md#execution) |

## What it does

Turns on Plan mode. Velune studies the project and writes a plan, but changes none of your files. Then you decide: keep it, run it, revise it or discard it.

Add a task to plan it straight away.

## Resume a paused plan

Run `/plan --status` to list saved plans for the current workspace and see unresolved checks and open checklist counts. Use `/plan --resume` to reopen the only waiting plan, or `/plan --resume NAME` to choose one. Review its Markdown file and reply `approve` to execute. Reopening a plan never grants permissions or runs commands.

Velune saves a local checkpoint when it creates or pauses a plan and before and after each top-level tool call during execution. The checkpoint contains the plan name and fingerprint, progress counts, short check labels and hashes for matching reruns. It excludes raw command arguments, output and approvals. A changed or missing plan cannot be reopened from its old checkpoint. A revised plan starts fresh.

## After an unexpected exit

Use `/plan --status` and `/plan --resume` in the same workspace. Velune checks that the plan still matches the reviewed file and that another session does not hold its execution lock. Recovery puts the plan back into the waiting state.

If the last operation has an unknown outcome, inspect the workspace, running services or external system before approving further work. The operation might already have taken effect. Velune does not automatically replay it or roll it back. Recognized interrupted foreground checks stay unresolved until a matching rerun passes.

## Examples

```text
/plan                                           # switch to Plan mode
/plan add rate limiting to the login endpoint   # plan one task now
```

## Good to know

- Plans are saved in `.velune/plans/`.
- You can also reply "approve" or "go ahead" later to run the plan.
- While a plan runs, Velune changes the files it names and runs ordinary commands without asking. Other files and risky actions ask again.
- Velune pauses completion if the latest checklist still has open items or a recognized foreground check failed or was blocked during execution. A passing rerun of the same command in the same directory clears that check. Examples include pytest, Ruff checks, npm test and npm run build.
- Unresolved checks and open checklist counts carry over when an unchanged plan resumes. Review remaining work before approving another turn.
- Ctrl+C, an error or leaving Plan mode pauses a running plan. It needs your approval to go on.

## Related

[/permissions](permissions.md) · [/tasks](tasks.md) · [Execution modes](../user-guide/execution-modes.md)
