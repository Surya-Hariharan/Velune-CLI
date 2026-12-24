# /plugin

*List, enable, disable, or reload declarative TOML/Markdown plugins.*

| | |
| --- | --- |
| **Usage** | `/plugin [list\|enable <name>\|disable <name>\|reload [name]\|show <name>]` |
| **Aliases** | `/plugins`, `/pl` |
| **Category** | [Tools](overview.md#tools) |

## What it does

Shows, turns on and turns off plugins. A plugin is a folder that can add commands, skills, hooks and MCP servers.

## Options

| Type | Result |
| --- | --- |
| `/plugin list` | List plugins |
| `/plugin enable <name>` | Enable a plugin |
| `/plugin disable <name>` | Disable a plugin |
| `/plugin reload` | Reload plugins |
| `/plugin show <name>` | Show a plugin's details |

## Examples

```text
/plugin list               # see installed plugins
/plugin show myplugin      # see what one adds
/plugin disable myplugin   # turn one off
/plugin reload             # read changed files again
```

## Good to know

- Plugins live in `~/.velune/plugins/`, or `.velune/plugins/` in a project you trust.
- A plugin can run commands on your computer. Read it before you enable it.

## Related

[/hooks](hooks.md) · [/mcp](mcp.md) · [/skills](skills.md) · [Writing plugins](../extending/plugins.md)
