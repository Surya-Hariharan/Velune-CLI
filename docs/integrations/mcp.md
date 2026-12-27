# MCP servers

*Connect Velune to other programs with the Model Context Protocol.*

MCP is a common way for AI programs to share tools. Velune can use tools from MCP servers, and can offer its own.

## Use another server's tools

Both the flat format below and an object wrapped in `{"mcpServers": {...}}` are accepted. Project servers still require a trusted workspace.

1. Create `.mcp.json` in your project, or `~/.mcp.json` for every project:

   ```json
   {
     "files": {
       "command": "npx",
       "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]
     },
     "my-api": {
       "type": "http",
       "url": "https://api.example.com/mcp",
       "headers": { "Authorization": "Bearer <token>" }
     }
   }
   ```

2. Trust the project when Velune asks.
3. Velune connects at the start. `/mcp` shows the state, and `/mcp tools` lists the tools.

Server names are at the top of the file. There is no `mcpServers` level around them.

| Kind of server | Fields |
| --- | --- |
| A program on this computer | `command`, `args`, `env` |
| `"type": "sse"` (used when `type` is missing) | `url`, `headers` |
| `"type": "http"` | `url`, `headers` |
| `"type": "ws"` | `url`, `headers` |

Values are used exactly as written. Keep a file with a real token out of version control.

### Where servers can be listed

| Place | Needs a trusted project |
| --- | --- |
| `.mcp.json` in the project | Yes |
| `~/.mcp.json` | No |
| `[mcp.servers]` in `velune.toml` | Yes |
| `MCP_SERVERS_JSON` | No |

If the same name appears twice in the first three, the lower one in this table wins. The variable only adds names that are missing. A server you add is connected within about 30 seconds. After changing one, restart Velune.

### What its tools may do

| Mode | A tool call |
| --- | --- |
| Manual | Asks |
| Plan | Refused |
| Auto | Runs, unless the server marks the tool as destructive. Then it asks |

### Limit the addresses

```toml
[mcp]
allowed_hosts = ["mcp.example.com"]
```

Addresses that give access to cloud passwords are always blocked.

## Offer Velune's tools to another program

Many programs, such as Claude Desktop, accept this:

```json
{
  "mcpServers": {
    "velune": { "command": "velune", "args": ["mcp", "serve"] }
  }
}
```

The other program can then ask Velune questions, search memories, look up functions and see what a change would affect. It can read but not change anything. `VELUNE_MCP_ALLOW_MUTATIONS=1` allows changes, and nobody is asked first.

If the other program uses a cloud model, what it reads through Velune goes there. Turns you had with a local model are left out of memory searches.

## Problems

| Problem | What to do |
| --- | --- |
| The server is not listed | Check `velune trust list`. An untrusted project's servers are skipped |
| It is listed but not connected | `/mcp connect <name>` shows the error |
| New tools do not appear | `/mcp refresh <name>` |
| The address is refused | It is blocked, contains a password or is not in `allowed_hosts` |

## Related

[/mcp](../slash-commands/mcp.md) · [velune mcp](../terminal-commands/mcp.md) · [Permissions and safety](../safety-and-data/permissions.md)
