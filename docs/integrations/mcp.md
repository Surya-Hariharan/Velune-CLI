# MCP servers

*Connect Velune to other programs with the Model Context Protocol.*

MCP is a common way for AI programs to share tools. Velune can use tools from MCP servers, and can offer its own.

## Connect a catalogue server

In chat, open `/mcp catalog` to choose a preset. Alternatively, run these commands in the project directory.

```sh
velune mcp search
velune mcp add microsoft-learn
velune mcp test microsoft-learn
velune ask --permission integrations "Use Microsoft Learn to find the Azure Functions Python quickstart and cite its URL."
```

| Preset | Setup |
| --- | --- |
| `microsoft-learn`, `context7` | Public documentation. Search text goes to the service. |
| `playwright` | Confirm npm installation of `@playwright/mcp@0.0.88`. Requires Node.js, npm and Edge on Windows or Chrome elsewhere. Uses an isolated headless browser, a temporary working directory and a limited tool list. |
| `github` | Enter a personal access token at the hidden prompt. Prefer minimal read permissions. Velune requests read-only access. |
| `figma`, `gitlab`, `supabase`, `vercel`, `sentry` | Experimental OAuth login through your browser. The provider must support this client's registration and loopback callback. Supabase requests read-only access. |

Approve setup only for services you want in this workspace. Velune verifies tool discovery before saving a preset. Login secrets use the encrypted credential store. `velune mcp login github` replaces a token after verification. Never paste secrets into chat. A browser profile is separate from your normal sessions, but it can still reach network services accessible from your computer.

Use `velune mcp restrict microsoft-learn microsoft_docs_search` to offer only search. Supply comma-separated tool names for multiple tools or `all` to restore the preset defaults. `disable` pauses reconnection, `enable` resumes it and `remove` deletes the workspace registration and local login. Removing a preset leaves shared packages and remote authorizations in place. Restart other sessions after changing settings.

`velune mcp doctor` contacts enabled servers and lists tools. It can start configured local programs. It does not exercise each tool. Chat attempts one reconnection for a failed public documentation service, without repeating a tool call. In a separate terminal, `velune mcp list` shows registrations without opening connections.

Chat loads configured servers on startup. Use `--permission integrations` with `ask` or `run` to connect for one command. `ask` uses Plan mode. Check completed operations before relying on the answer. Selecting a service sends requested arguments to that service, and tool descriptions and results can enter the model context.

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
       "url": "https://api.example.com/mcp"
     }
   }
   ```

2. Trust the project when Velune asks.
3. Velune connects at the start. `/mcp` shows the state, and `/mcp tools` lists the tools.

Use either format consistently within a file. Catalogue names are reserved while enabled or disabled.

| Kind of server | Fields |
| --- | --- |
| A program on this computer | `command`, `args`, `env` |
| `"type": "sse"` (used when `type` is missing) | `url`, `headers` |
| `"type": "http"` | `url`, `headers` |
| `"type": "ws"` | `url`, `headers` |

Values are used literally. Never put credentials in project files. Custom local commands can run when Velune connects, before any individual tool approval.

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
| Plan | Only reviewed Microsoft Learn and Context7 catalogue lookups |
| Auto | Reviewed catalogue documentation lookups run. Other calls require approval. |

Server-provided read-only hints cannot reduce the approval requirement. A destructive flag always raises the risk. Without an interactive approver, calls requiring approval are refused.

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
