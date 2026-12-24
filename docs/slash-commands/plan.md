# /plan

*Plan mode: write a plan to .velune/plans/, change nothing until you approve.*

| | |
| --- | --- |
| **Usage** | `/plan [task]` |
| **Aliases** | None |
| **Category** | [Execution](overview.md#execution) |

## What it does

Turns on Plan mode. Velune studies the project and writes a plan, but changes none of your files. Then you decide: keep it, run it, revise it or discard it.

Add a task to plan it straight away.

## Examples

```text
/plan                                           # switch to Plan mode
/plan add rate limiting to the login endpoint   # plan one task now
```

## Good to know

- Plans are saved in `.velune/plans/`.
- You can also reply "approve" or "go ahead" later to run the plan.
- While a plan runs, anything outside its list of files asks again.
- Ctrl+C, an error or leaving Plan mode pauses a running plan. It needs your approval to go on.

## Related

[/manual](manual.md) · [/auto](auto.md) · [/todos](todos.md) · [Execution modes](../user-guide/execution-modes.md)
