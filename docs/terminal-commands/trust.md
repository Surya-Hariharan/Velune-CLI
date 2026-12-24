# velune trust

*Choose which folders Velune trusts.*

## What it does

A trusted folder may load its own hooks, MCP servers, provider addresses and settings. In other folders Velune ignores them, so a project you just downloaded cannot start programs or redirect your data.

## Commands

| Command | Result |
| --- | --- |
| `velune trust add [path]` | Trusts a folder |
| `velune trust forget [path]` | Stops trusting a folder |
| `velune trust list` | Lists trusted folders |

## Examples

```bash
velune trust add                    # trust the current folder
velune trust list                   # see trusted folders
velune trust forget ~/old-project   # stop trusting one
```

## Good to know

- Look at a project's `.velune/` folder and `.mcp.json` before you trust it.

## Related

[Permissions and safety](../safety-and-data/permissions.md)
