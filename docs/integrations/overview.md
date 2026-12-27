# Integrations

*Let Velune work with your other tools.*

| Page | What it covers |
| --- | --- |
| [MCP servers](mcp.md) | Use tools from other programs, or give Velune's tools to them |
| [Docker](docker.md) | Containers, images, volumes and Compose |
| [Databases](databases.md) | PostgreSQL, MySQL, MariaDB and Supabase |
| [Postman](postman.md) | Collections and environments from Postman |
| [HTTP APIs](http.md) | Requests, checks, collections and OpenAPI |

## What connects by itself

When you start Velune, it looks for these on your computer and lists what it found on the welcome screen:

| Tool | Connects by itself |
| --- | --- |
| Docker | When it is running |
| PostgreSQL, MySQL, MariaDB | With a password you saved, or the one in the `.env` of a [trusted project](../safety-and-data/permissions.md) |
| Postman | After you saved an API key |

For anything else that is found, `/resource connect <id>` asks once for what is missing. Velune never guesses a password. This works in the interactive session, not in one-shot commands such as `velune ask`.

## How they work together

1. Open the project. For MCP servers, add `.mcp.json`.
2. Ask in plain words, for example "why is the web container restarting?"
3. The model turns on the integration it needs and uses it. It cannot see your passwords, only the name of a connection.

Every action follows your [execution mode](../user-guide/execution-modes.md): reading is free, changes ask in Manual mode, and risky changes always ask.

`/resource info <id>` lists everything an integration can do.

## Keep them away from the model

```toml
[resources]
expose_to_model = false
```

`/resource` still works for you.
