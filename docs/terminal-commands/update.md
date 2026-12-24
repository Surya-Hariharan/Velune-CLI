# velune update

*Get a newer version.*

```text
velune update [options]
```

## What it does

Checks for a new version and installs it. This works for copies installed with the installer or uv. For some other copies, Velune shows the command to run.

## Options

| Option | Meaning |
| --- | --- |
| `--check` | Only look. Changes nothing |
| `--pre` | With `--check`, include test versions |
| `--json` | Write output that programs can read |

## Examples

```bash
velune update --check   # only look
velune update           # install the newest version
```

## Good to know

- On Windows the update starts once every Velune window is closed. The next start tells you the result.

## Related

[Updating and removing](../getting-started/updating-and-removing.md) · [Exit codes](../safety-and-data/lifecycle-commands.md#exit-codes)
