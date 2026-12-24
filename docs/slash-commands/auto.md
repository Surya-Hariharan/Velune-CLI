# /auto

*Auto mode: change the workspace without asking (high-risk still asks).*

| | |
| --- | --- |
| **Usage** | `/auto` |
| **Aliases** | None |
| **Category** | [Execution](overview.md#execution) |

## What it does

Turns on Auto mode. Velune changes files and runs commands inside the project without asking, and keeps going until the task is done.

## Examples

```text
/auto   # let Velune work on its own
```

## Good to know

- Risky operations still ask, such as `git reset --hard`, a force-push or deleting whole folders. So does reading secrets.
- Nothing outside the project folder is changed.
- Commit your work first, so you can compare and undo.
- Text after the command is not sent to the model.

## Related

[/manual](manual.md) · [/plan](plan.md) · [/diff](diff.md) · [/rewind](rewind.md)
