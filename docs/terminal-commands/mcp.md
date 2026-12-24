# velune mcp

*Use MCP from the terminal.*

## What it does

Lets other programs use Velune's tools, or tests a connection to an MCP server.

## Commands

| Command | Result |
| --- | --- |
| `velune mcp connect <server-url> <name>` | Connects to a server by its address and lists its tools |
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
