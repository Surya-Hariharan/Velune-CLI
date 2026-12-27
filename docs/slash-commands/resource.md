# /resource

*Connect and inspect Docker, PostgreSQL, MySQL, MariaDB, Postman, Supabase and HTTP APIs.*

| | |
| --- | --- |
| **Usage** | `/resource [list\|discover\|configure <id> [name]\|connect <id> [name]\|disconnect <id>\|status\|info <id>]` |
| **Aliases** | `/resources`, `/res` |
| **Category** | [Resources](overview.md#resources) |

## What it does

Connects Velune to your tools and shows what each connection can do. [What connects by itself](../integrations/overview.md#what-connects-by-itself) needs no command.

## Options

| Type | Result |
| --- | --- |
| `/resource list` | Show all resources and their state. `/resource status` does the same |
| `/resource discover` | Look for them on this computer |
| `/resource configure <id> [name]` | Save an address and password, or a Postman API key, and connect. Add a name to keep several database connections |
| `/resource configure http <reference>` | Save a credential for an HTTP API |
| `/resource connect <id> [name]` | Connect to a saved profile. For databases, use the optional name to select one |
| `/resource disconnect <id>` | Disconnect |
| `/resource info <id>` | List every action and its permission |

## Examples

```text
/resource discover                                 # what is there?
/resource connect mysql                            # asks for the password once
/resource configure mariadb reports --allow-remote --read-only
/resource configure supabase staging
/resource connect supabase staging
/resource configure postgres staging --read-only   # a named, read-only connection
```

## Good to know

- Options for `configure`: `--env <label>`, `--read-only`, `--allow-remote` and `--tls require|verify-ca|verify-full`.
- Passwords are encrypted. The model sees only the connection's name.
- Remote SQL servers require `--allow-remote`. Supabase uses its HTTPS Data API.
- MariaDB shares the MySQL connector. Disconnecting either name closes all sessions on that connector.
- Changes follow your execution mode, like changes to files.

## Related

[/mcp](mcp.md) · [/disconnect](disconnect.md) · [Docker](../integrations/docker.md) · [Databases](../integrations/databases.md) · [Postman](../integrations/postman.md) · [HTTP APIs](../integrations/http.md)
