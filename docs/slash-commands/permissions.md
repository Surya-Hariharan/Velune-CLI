# /permissions

*View permissions, change execution mode or inspect the sandbox.*

| | |
| --- | --- |
| **Usage** | `/permissions [manual\|plan\|auto\|sandbox\|status]` |
| **Aliases** | None |
| **Category** | [Execution](overview.md#execution) |

## What it does

Decides how much Velune may do without asking. With nothing after it, the command shows the current mode.

## Options

| Type | Result |
| --- | --- |
| `/permissions manual` | Ask before every change. This is the default |
| `/permissions plan` | Switch to Plan mode. To plan a task straight away, use [/plan](plan.md) |
| `/permissions auto` | Change files and run commands in the project without asking. Risky actions still ask |
| `/permissions sandbox` | Show whether commands run directly on your computer or in Docker |
| `/permissions status` | Show the current mode |

## Examples

```text
/permissions          # which mode am I in?
/permissions auto     # let Velune work on its own
/permissions manual   # ask me again
```

## Good to know

- Shift+Tab switches between the modes.
- `/permissions sandbox` only shows the setting. Turn Docker on with `execution.docker_sandbox`. See [Docker](../integrations/docker.md).
- Without Docker, commands run as your user. Velune limits which programs may start, but this is not full isolation.
- Commit your work before you switch to Auto. Auto changes nothing outside the project.

## Related

[/plan](plan.md) · [/effort](effort.md) · [Execution modes](../user-guide/execution-modes.md) · [Permissions and safety](../safety-and-data/permissions.md)
