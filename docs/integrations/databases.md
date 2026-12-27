# Databases

*Ask questions about PostgreSQL, MySQL, MariaDB and Supabase, and make approved changes.*

## Set up

Velune looks for database processes, Windows services, default listeners and published ports on a connected local Docker engine. A port alone is an unverified hint. Confirm the destination before entering credentials. It needs the password once, in one of two ways:

- **From the project.** If the project's `.env` holds an address such as `DATABASE_URL=postgresql://user:password@localhost:5432/shop`, Velune connects with it. It does so only in a [trusted project](../safety-and-data/permissions.md) and only to a database on this computer. Nothing is copied or saved.
- **From you.** Velune asks for the address, user and password, encrypts them and connects:

  ```text
  /resource connect postgres
  ```

A replacement is checked before saving. Retry a failed change with `/resource configure postgres` or `/resource configure mysql`. From then on it connects at every start, if the database is on this computer. A connection you saved comes before the one in `.env`. To turn this off, set `auto_connect = false` under `[resources.postgres]` or `[resources.mysql]`.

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
- Group data changes in a transaction on transactional tables. Each change asks. Run MySQL schema changes separately because they can implicitly commit earlier changes.
- At most 200 rows are returned. Columns named like `password` or `token` are masked.

## Reviewing and moving data

- `migration_preview` classifies one statement without executing it. It flags destructive operations and MySQL implicit commit risk. It does not simulate a migration or verify dependencies.
- `lock_waits` shows blocking and waiting IDs using PostgreSQL activity or MySQL Performance Schema. Visibility depends on server privileges.
- `export_csv` returns bounded CSV text for a read query. Check truncation and masking before using it. Text that could be a spreadsheet formula gets a leading apostrophe. This is for small reports, not lossless backup.
- `import_csv` accepts a simple table name and inline CSV with unique column headers. Use non-sensitive text only. Each insert asks for approval and binds at most 64 values. No local file is opened.

When a query mentions sensitive identifiers, Velune conservatively masks the entire result if it cannot safely track aliases. Prefer selecting only the columns you need.

## MariaDB

For a hosted server, get its DNS hostname, port, database name and a read-only account from your provider. Allow connections from your current IP in the provider's network settings if required.

```text
/resource configure mariadb reports --allow-remote --tls verify-full --read-only
/resource status
/resource info mariadb
```

Enter the hostname without a URL scheme, the port (usually 3306), database, username and password at the prompts. Use the hostname on the server certificate. If verification fails, check that hostname and the provider's CA trust instructions. After connecting, ask Velune to list tables on the `reports` connection. Reconnect with `/resource connect mariadb reports`.

MariaDB uses the MySQL connector, so profiles, `[resources.mysql]` settings and `mysql__` tools are shared. Use distinct names for each server. For local discovery Velune also recognizes `MARIADB_URL` and `DATABASE_URL_MARIADB` in a project's `.env`.

## Supabase

1. Copy the HTTPS project URL from Supabase and find the [project API keys](https://supabase.com/docs/guides/getting-started/api-keys).
2. Run `/resource configure supabase staging`. Enter the project URL, such as `https://example.supabase.co`, then the publishable key or legacy anon key at the masked prompt.
3. Leave the optional secret or service-role key blank for normal reads. Velune verifies the public key against the Data API schema before saving. The privileged key is only used for approved privileged operations.
4. Run `/resource status`, then ask Velune to list the tables visible on the `staging` Supabase connection. Reconnect later with `/resource connect supabase staging`.

If verification fails, check that the URL and key belong to the same project and that the Data API exposes its schema. A successful connection can still return no rows when row-level security limits anonymous reads.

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
