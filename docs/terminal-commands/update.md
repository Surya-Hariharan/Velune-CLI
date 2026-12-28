# velune update

*Get a newer version.*

```text
velune upgrade [options]
velune update [options]
```

## What it does

Both commands use the same updater. Eligible uv tools can upgrade directly. Windows also supports pip user installs and pip virtual environments. Other installations may need a manual package manager command.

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
