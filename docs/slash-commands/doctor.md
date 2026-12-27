# /doctor

*Run environment health checks across all subsystems.*

| | |
| --- | --- |
| **Usage** | `/doctor [hardware\|trace [limit] [type-filter]]` |
| **Aliases** | `/diag` |
| **Category** | [System](overview.md#system) |

## What it does

Checks the installation, providers, storage, configuration and skills, and says what is wrong. It is the first thing to run when something does not work.

## Options

| Type | Result |
| --- | --- |
| `/doctor hardware` | Your processor, graphics cards, memory and disks, and the size of local model that suits them |
| `/doctor trace [limit] [type-filter]` | Recent events in this project: model calls, tool calls, permission decisions and errors. Shows 20 unless you give a number |

## Examples

```text
/doctor                 # run all checks
/doctor hardware        # what can this computer run?
/doctor trace 50 tool   # the last 50 tool events
```

## Good to know

- `velune doctor` in the terminal runs the same checks and can also repair problems with `--fix`.
- `/doctor hardware` leaves out the computer's name and serial numbers but shows disk names. Check the output before you share it.
- `velune logs --follow` in the terminal shows events as they happen.

## Related

[/status](status.md) · [velune doctor](../terminal-commands/doctor.md) · [velune logs](../terminal-commands/logs.md)
