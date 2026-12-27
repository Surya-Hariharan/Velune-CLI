# velune mcp

*Use MCP from the terminal.*

## What it does

Lets other programs use Velune's tools, or tests a connection to an MCP server.

## Commands

| Command | Result |
| --- | --- |
| `velune mcp connect <server-url> <name>` | Connects to a server by its address and lists its tools |
| `velune mcp search [text]` | Find catalogue presets |
| `velune mcp list` | List configured servers |
| `velune mcp add <name>` | Verify and save a preset for this workspace |
| `velune mcp login <name>` | Refresh a credential |
| `velune mcp test <name>` or `tools <name>` | Discover tools |
| `velune mcp doctor` | Check all enabled connections |
| `velune mcp restrict <name> <tools>` | Supply comma-separated names or `all` |
| `velune mcp enable <name>` or `disable <name>` | Change automatic connection |
| `velune mcp remove <name>` | Forget a preset and its local login |
| `velune mcp serve` | Offers Velune's tools to an MCP client, such as Claude Desktop or an editor |

## Examples

```bash
velune mcp serve                                    # start the server
velune mcp connect http://localhost:8000/sse docs   # test a server
```

## Good to know

- `serve` only allows reading, unless you set `VELUNE_MCP_ALLOW_MUTATIONS=1`.

## Related

[MCP guide](../integrations/mcp.md) · [/mcp](../slash-commands/mcp.md)
