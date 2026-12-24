# /doctor

*Run environment health checks across all subsystems.*

| | |
| --- | --- |
| **Usage** | `/doctor` |
| **Aliases** | `/diag` |
| **Category** | [System](overview.md#system) |

## What it does

Checks the installation, providers, storage, configuration and skills, and says what is wrong. It is the first thing to run when something does not work.

## Examples

```text
/doctor   # run all checks
```

## Good to know

- `velune doctor` in the terminal runs the same checks and can also repair problems with `--fix`.

## Related

[/rig](rig.md) · [/trace](trace.md) · [/dashboard](dashboard.md) · [velune doctor](../terminal-commands/doctor.md)
