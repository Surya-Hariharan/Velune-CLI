# Databases

*Ask questions about PostgreSQL, MySQL, MariaDB and Supabase, and make approved changes.*

## Set up

1. Add the driver. Supabase needs none.

   | Database | Extra |
   | --- | --- |
   | PostgreSQL | `velune-cli[postgres]` |
   | MySQL, MariaDB | `velune-cli[mysql]` |

   [Optional extras](../getting-started/optional-extras.md) shows how to add one.

2. Save the connection. Velune asks for the address, user and password and encrypts them:

   ```text
   /resource configure postgres
   ```

You can keep several, each with a name:

```text
/resource configure postgres staging --env staging --read-only
/resource configure postgres prod --env production --allow-remote --tls verify-full
```

| Option | Meaning |
| --- | --- |
| `--env <label>` | A label, such as `staging` or `production`, shown when Velune asks |
| `--read-only` | Refuse every change |
| `--allow-remote` | Allow a database on another computer. The connection must be encrypted |
| `--tls <mode>` | `require`, `verify-ca` or `verify-full` (default) |

The model sees the name of a connection, never the password.

## What you can ask

```text
which tables reference orders?
how many users signed up last week?
in staging, set the status of order 42 to shipped
```

## What needs your approval

| Action | Manual | Plan | Auto |
| --- | --- | --- | --- |
| Look at tables, run a query that only reads | allowed | allowed | allowed |
| Change data or tables | asks | refused | asks |
| Change users, rights or server settings | refused | refused | refused |
| Any change on a read-only connection | refused | refused | refused |

Even Auto mode asks before every change to a database.

- Queries that only read run in a read-only transaction, so the database itself refuses changes.
- One statement at a time.
- Several changes can be made in a transaction. Each asks, and nothing is saved until the end.
- At most 200 rows are returned. Columns named like `password` or `token` are masked.

## Supabase

Velune reads through Supabase's API, and your row-level security rules apply. Using the service-role key, which goes around those rules, always asks.

For SQL on a Supabase database, set it up as a `postgres` connection.

## Settings

```toml
[resources.postgres]
default_connection = "dev"
statement_timeout = 30                # seconds
max_rows = 200
redact_columns = ["ssn", "card_*"]    # more columns to mask

[resources.postgres.connections.staging]
environment = "staging"
read_only = true
```

`[resources.mysql]` and `[resources.supabase]` work the same way. Never put a password here.

## Related

[/resource](../slash-commands/resource.md) · [Permissions and safety](../safety-and-data/permissions.md)
