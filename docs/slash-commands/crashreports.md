# /crashreports

*Show or toggle opt-in local crash reporting (off by default, never transmitted).*

| | |
| --- | --- |
| **Usage** | `/crashreports [on\|off]` |
| **Aliases** | `/crash-reports` |
| **Category** | [Settings](overview.md#settings) |

## What it does

Turns local crash reports on or off. When on, a crash writes a report to a file on your computer. Nothing is ever sent.

## Examples

```text
/crashreports      # show the setting
/crashreports on   # keep reports
```

## Good to know

- Reports are saved in `~/.velune/crash_reports/`, with secrets masked. Read one before you attach it to a bug report.

## Related

[/doctor](doctor.md) · [Data on your computer](../safety-and-data/data-inventory.md)
