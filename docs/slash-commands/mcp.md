# /mcp

*Inspect MCP servers, tools, and resources — connect external capabilities.*

| | |
| --- | --- |
| **Usage** | `/mcp [servers\|tools\|resources\|connect <name>\|disconnect <name>\|refresh <name>]` |
| **Aliases** | None |
| **Category** | [MCP](overview.md#mcp) |

## What it does

Shows and connects MCP servers. These are programs that give the model extra tools, such as access to an issue tracker.

## Options

| Type | Result |
| --- | --- |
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

- Servers are declared in `.mcp.json` or in `velune.toml`. There is no `/mcp add`.
- A project's `.mcp.json` is read only in folders you trust.

## Related

[/resource](resource.md) · [/disconnect](disconnect.md) · [MCP guide](../integrations/mcp.md)
