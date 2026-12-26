# /config

*Show settings or configure Vim, web search and crash reports.*

| | |
| --- | --- |
| **Usage** | `/config [vim\|websearch\|crashreports] [value]` |
| **Aliases** | `/cfg` |
| **Category** | [Settings](overview.md#settings) |

## What it does

Use `/config vim on`, `/config websearch status` or `/config crashreports off` to manage individual preferences.

Shows the settings in use: project folder, provider, model, mode, theme and which configuration file was read. The bare command is read-only.

## Examples

```text
/config   # see the current settings
```

## Good to know

- Change a setting with its own command, such as `/theme` or `/effort`, or with `velune config set` in the terminal.

## Related

[/permissions](permissions.md) · [/effort](effort.md) · [/theme](theme.md) · [/model](model.md) · [Configuration file](../configuration/configuration-file.md)
