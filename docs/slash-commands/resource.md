# /resource

*Connect and inspect Docker, PostgreSQL, MySQL, Postman, Supabase and HTTP APIs.*

| | |
| --- | --- |
| **Usage** | `/resource [list\|discover\|configure <id>\|connect <id>\|disconnect <id>\|status\|info <id>]` |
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
| `/resource connect <id>` | Connect. Asks for the password or key if none is saved |
| `/resource disconnect <id>` | Disconnect |
| `/resource info <id>` | List every action and its permission |

## Examples

```text
/resource discover                                 # what is there?
/resource connect mysql                            # asks for the password once
/resource configure postgres staging --read-only   # a named, read-only connection
```

## Good to know

- Options for `configure`: `--env <label>`, `--read-only`, `--allow-remote` and `--tls require|verify-ca|verify-full`.
- Passwords are encrypted. The model sees only the connection's name.
- A database on another computer is refused unless you add `--allow-remote`.
- Changes follow your execution mode, like changes to files.

## Related

[/mcp](mcp.md) · [/disconnect](disconnect.md) · [Docker](../integrations/docker.md) · [Databases](../integrations/databases.md) · [Postman](../integrations/postman.md) · [HTTP APIs](../integrations/http.md)
