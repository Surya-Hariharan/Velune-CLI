# velune uninstall

*Remove the program.*

```text
velune uninstall [options]
```

## What it does

Removes Velune but keeps your data: settings, keys, memories, skills and projects.

## Options

| Option | Meaning |
| --- | --- |
| `--yes` | Do not ask. All safety checks still run |
| `--json` | Write output that programs can read |

## Examples

```bash
velune uninstall   # remove the program
```

## Good to know

- To delete your data too, run `velune purge-data` first.
- Only copies installed with uv can be removed this way. On Windows, Velune shows the steps to do yourself.
- `--yes` lets any script remove the program without asking you.

## Related

[velune purge-data](purge-data.md) · [Updating and removing](../getting-started/updating-and-removing.md)
