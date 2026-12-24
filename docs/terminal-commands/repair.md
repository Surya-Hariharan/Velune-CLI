# velune repair

*Reinstall the same version.*

```text
velune repair [options]
```

## What it does

Installs the version you already have again, to fix damaged files. It never changes the version, and your data stays.

## Options

| Option | Meaning |
| --- | --- |
| `--json` | Write output that programs can read |

## Examples

```bash
velune repair   # reinstall
```

## Good to know

- Only copies installed with uv can be repaired this way. On Windows, Velune shows the steps to do yourself.

## Related

[velune doctor](doctor.md) · [Lifecycle commands](../safety-and-data/lifecycle-commands.md)
