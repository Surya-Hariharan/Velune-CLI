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
| Postman | Startup checks for a saved key offline. Connect or use the API to verify it. |

For anything else that is found, `/resource connect <id>` asks once for what is missing. Velune never guesses a password. Set up credentials interactively. The one-shot commands can then use the same connections with a tool-capable model and the integrations permission profile. They open sessions on demand and close them at the end.

```sh
velune ask --permission integrations "Which PostgreSQL customers have no orders?"
velune run --permission integrations "Check Docker logs for the worker"
```

With this profile, Velune uses a single agent focused on the requested service unless you select a skill with `--skill`. Check the list of completed operations at the end of the answer. A schema lookup alone cannot confirm a query result.

`ask` works outside a project and uses Plan mode. `run` requires an initialized Git project. Use `--dry-run` for Plan mode. A call that needs approval is refused when nobody can answer. Set `resources.expose_to_model = false` to disable integration tools for the model.

## How they work together

1. Open the project. For MCP servers, add `.mcp.json`.
2. Ask in plain words, for example "why is the web container restarting?"
3. Velune offers a small set of relevant operations when your task names a service. The model can enable more tools during the conversation. Use named credentials and keep secrets out of prompts and logs.

Every action follows your [execution mode](../user-guide/execution-modes.md): reading is free, changes ask in Manual mode, and risky changes always ask.

`/resource info <id>` lists everything an integration can do.

## Keep them away from the model

```toml
[resources]
expose_to_model = false
```

`/resource` still works for you.
