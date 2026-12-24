# Integrations

*Let Velune work with your other tools.*

| Page | What it covers |
| --- | --- |
| [MCP servers](mcp.md) | Use tools from other programs, or give Velune's tools to them |
| [Docker](docker.md) | Containers, images, volumes and Compose |
| [Databases](databases.md) | PostgreSQL, MySQL, MariaDB and Supabase |
| [HTTP APIs](http.md) | Requests, checks, collections and OpenAPI |

## How they work together

1. Set one up with `/resource`, or with `.mcp.json` for MCP servers.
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
