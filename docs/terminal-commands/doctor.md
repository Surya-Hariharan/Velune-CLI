# velune doctor

*Check that everything works.*

```text
velune doctor [options]
```

## What it does

Checks the installation, providers, models, storage and settings, and explains each problem it finds.

## Options

| Option | Meaning |
| --- | --- |
| `--perf` | Measure how fast Velune starts |
| `--fix` | Repair what can be repaired safely |
| `--json` | Write output that programs can read |

## Examples

```bash
velune doctor          # run all checks
velune doctor --fix    # repair what can be repaired safely
velune doctor --json   # output for a bug report
```

## Good to know

- If your shell cannot find `velune`, run `python -m velune doctor`. On Windows, adding `--fix` also corrects your `PATH`.
- The exit code is not zero only when the installation itself has a problem. A missing key does not count.
- In `--json`, your home folder is shortened to `~`.

## Related

[Troubleshooting](../user-guide/troubleshooting.md) · [/doctor](../slash-commands/doctor.md)
