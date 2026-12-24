# velune config

*Read and change settings.*

## What it does

Reads and writes `velune.toml`. Name a setting by its section and key, such as `execution.mode`.

## Commands

| Command | Result |
| --- | --- |
| `velune config set <key> <value>` | Changes a setting |
| `velune config get <key>` | Shows one setting |
| `velune config show` | Shows all settings |

## Examples

```bash
velune config show                      # all settings
velune config get execution.mode        # one setting
velune config set execution.mode plan   # change it
```

## Related

[Configuration file](../configuration/configuration-file.md) · [/config](../slash-commands/config.md)
