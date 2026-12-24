# /resource

*Connect and inspect local resources — Docker, PostgreSQL, MySQL, Supabase.*

| | |
| --- | --- |
| **Usage** | `/resource [list\|discover\|configure <id>\|connect <id>\|disconnect <id>\|status\|info <id>]` |
| **Aliases** | `/resources`, `/res` |
| **Category** | [Resources](overview.md#resources) |

## What it does

Connects Velune to Docker, PostgreSQL, MySQL, Supabase and HTTP APIs, and shows what each connection can do.

## Options

| Type | Result |
| --- | --- |
| `/resource list` | Show all resources and their state. `/resource status` does the same |
| `/resource discover` | Look for them on this computer |
| `/resource configure <id> [name]` | Save an address and password. Add a name to keep several connections |
| `/resource configure http <reference>` | Save a credential for an HTTP API |
| `/resource connect <id>` | Connect |
| `/resource disconnect <id>` | Disconnect |
| `/resource info <id>` | List every action and its permission |

## Examples

```text
/resource discover                                 # what is there?
/resource connect docker                           # Docker needs no setup
/resource configure postgres staging --read-only   # a named, read-only connection
```

## Good to know

- Options for `configure`: `--env <label>`, `--read-only`, `--allow-remote` and `--tls require|verify-ca|verify-full`.
- Passwords are encrypted. The model sees only the connection's name.
- A database on another computer is refused unless you add `--allow-remote`.
- Changes follow your execution mode, like changes to files.

## Related

[/mcp](mcp.md) · [/disconnect](disconnect.md) · [Docker](../integrations/docker.md) · [Databases](../integrations/databases.md) · [HTTP APIs](../integrations/http.md)
