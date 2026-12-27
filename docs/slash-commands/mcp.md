# /mcp

*Inspect MCP servers, tools, and resources — connect external capabilities.*

| | |
| --- | --- |
| **Usage** | `/mcp [catalog\|search\|add\|login\|list\|tools\|resources\|test\|doctor\|enable\|disable\|restrict\|remove\|servers\|connect\|disconnect\|refresh] [name]` |
| **Aliases** | None |
| **Category** | [MCP](overview.md#mcp) |

## What it does

Shows and connects MCP servers. These are programs that give the model extra tools, such as access to an issue tracker.

## Options

| Type | Result |
| --- | --- |
| `/mcp catalog` | Choose a preset |
| `/mcp search [text]` | Find available presets |
| `/mcp add <name>` | Confirm setup and verify discovery |
| `/mcp login <name>` | Renew a login |
| `/mcp test <name>` | Check a connection |
| `/mcp doctor` | Check enabled connections |
| `/mcp restrict <name> <tool1,tool2>` | Limit a preset's tools or use `all` to reset |
| `/mcp disable <name>` | Disconnect until enabled |
| `/mcp enable <name>` | Resume connection |
| `/mcp remove <name>` | Remove a preset and its saved login |
| `/mcp servers` | List the servers |
| `/mcp tools [server]` | List their tools |
| `/mcp resources [server]` | List their resources |
| `/mcp connect <name>` | Connect now and at every start |
| `/mcp disconnect <name>` | Disconnect, also at the next start |
| `/mcp refresh <name>` | Reload a server's tools |

## Examples

```text
/mcp servers            # what is available?
/mcp connect myserver   # connect one
/mcp tools myserver     # see what it can do
```

## Good to know

- Use `/mcp add` for presets and `.mcp.json` for custom servers.
- A project's `.mcp.json` is read only in folders you trust.

## Related

[/resource](resource.md) · [/disconnect](disconnect.md) · [MCP guide](../integrations/mcp.md)
