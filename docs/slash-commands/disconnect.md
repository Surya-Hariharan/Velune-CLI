# /disconnect

*Disconnect a provider, MCP server or resource.*

| | |
| --- | --- |
| **Usage** | `/disconnect [ollama\|cloud <provider-id>\|<provider-id>\|mcp <name>\|resource <id>]` |
| **Aliases** | None |
| **Category** | [Providers](overview.md#providers) |

## What it does

Turns off a model provider, an MCP server or a resource. Nothing is deleted: your saved keys and model files stay, and `/connect` turns the provider back on.

## Options

| Type | Result |
| --- | --- |
| `/disconnect ollama` | Disconnect Ollama and keep model files |
| `/disconnect cloud <provider-id>` | Disconnect a cloud provider |
| `/disconnect mcp <name>` | Disconnect an MCP server |
| `/disconnect resource <id>` | Disconnect a local resource |
| `/disconnect <provider-id>` | Disconnect any other provider, such as `lmstudio` |

## Examples

```text
/disconnect ollama            # stop using Ollama
/disconnect cloud openai      # stop using a cloud provider
/disconnect mcp docs          # disconnect the MCP server named docs
/disconnect resource docker   # disconnect Docker
```

## Good to know

- If Velune started a local server for you, disconnecting stops it.
- To delete a saved key, use `velune provider remove <id>` in the terminal.

## Related

[/connect](connect.md) · [/mcp](mcp.md) · [/resource](resource.md)
