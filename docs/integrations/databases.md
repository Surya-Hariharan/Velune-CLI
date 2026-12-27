# Databases

*Ask questions about PostgreSQL, MySQL, MariaDB and Supabase, and make approved changes.*

## Set up

Velune finds a PostgreSQL or MySQL server on your computer by itself. It needs the password once, in one of two ways:

- **From the project.** If the project's `.env` holds an address such as `DATABASE_URL=postgresql://user:password@localhost:5432/shop`, Velune connects with it. It does so only in a [trusted project](../safety-and-data/permissions.md) and only to a database on this computer. Nothing is copied or saved.
- **From you.** Velune asks for the address, user and password, encrypts them and connects:

  ```text
  /resource connect postgres
  ```

From then on it connects at every start, if the database is on this computer. A connection you saved comes before the one in `.env`. To turn this off, set `auto_connect = false` under `[resources.postgres]` or `[resources.mysql]`.

PostgreSQL is not available on Windows on ARM64.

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
auto_connect = true                   # connect when Velune starts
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
