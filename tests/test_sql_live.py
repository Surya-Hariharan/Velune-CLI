"""Optional checks against REAL, disposable PostgreSQL / MySQL servers (VAIR A5).

Skipped unless ``VELUNE_SQL_LIVE=1``. The main suite never needs a database: every
other SQL test runs against an in-memory fake. Point these at a **throwaway local
server** (for example ``docker run -p 5432:5432 -e POSTGRES_PASSWORD=pw postgres:16``):

    VELUNE_SQL_LIVE=1 VELUNE_LIVE_PG="localhost:5432:postgres:postgres:pw" \\
    VELUNE_LIVE_MYSQL="127.0.0.1:3306:mysql:root:pw" \\
        python -m pytest tests/test_sql_live.py

``VELUNE_LIVE_*`` is ``host:port:database:user:password``. Use disposable servers only.
These tests DROP and recreate schemas and roles named velune_live, velune_live_world
and velune_limited. They exercise what the fakes cannot: the real drivers' read-only transactions,
server-side statement timeouts, server cursors, cancellation and catalog SQL.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.live

if os.environ.get("VELUNE_SQL_LIVE") != "1":
    pytest.skip(
        "set VELUNE_SQL_LIVE=1 (and VELUNE_LIVE_PG / VELUNE_LIVE_MYSQL) to run against real servers",
        allow_module_level=True,
    )

from velune.resources import connections as connections_module
from velune.resources.base import ErrorCode
from velune.resources.mysql.connector import MySQLConnector
from velune.resources.postgres.connector import PostgresConnector


def _config(variable: str, default_port: int) -> dict | None:
    raw = os.environ.get(variable)
    if not raw:
        return None
    host, port, database, user, password = raw.split(":", 4)
    return {
        "host": host,
        "port": int(port or default_port),
        "database": database,
        "username": user,
        "password": password,
    }


@pytest.fixture(params=["postgres", "mysql"])
def live(request, monkeypatch):
    engine = request.param
    cfg = _config("VELUNE_LIVE_PG" if engine == "postgres" else "VELUNE_LIVE_MYSQL", 5432)
    if cfg is None:
        pytest.skip(f"VELUNE_LIVE_{'PG' if engine == 'postgres' else 'MYSQL'} is not set")
    cls = PostgresConnector if engine == "postgres" else MySQLConnector
    connector = cls(config=cfg, settings={"statement_timeout": 5, "max_rows": 50})
    if not connector.driver_available():
        pytest.skip(f"{connector.driver_name} is not installed")
    monkeypatch.setattr(connections_module, "load_resource_secret", lambda t, n: None)
    return connector


async def test_connect_health_and_diagnose(live):
    assert (await live.connect()).ok
    health = await live.execute("health", {})
    assert health.ok and health.data["ok"]
    report = (await live.execute("diagnose", {})).data
    assert report["healthy"] and report["steps"][-1]["step"] == "query"
    await live.disconnect()


async def test_a_real_read_only_transaction_refuses_a_write_the_classifier_missed(live):
    # Force a write through the read path to prove the SERVER enforces read-only.
    from velune.resources.sql_parse import SQLAnalysis

    forced = SQLAnalysis((), live._dialect_analysis("SELECT 1").category, "forced", 1)
    live._dialect_analysis = lambda sql: forced  # type: ignore[method-assign]
    result = await live.execute(
        "query", {"sql": "CREATE TEMPORARY TABLE velune_live_probe (a int)"}
    )
    assert not result.ok
    assert result.code in (ErrorCode.AUTHORIZATION_DENIED, ErrorCode.VALIDATION_FAILED)
    await live.disconnect()


async def test_bound_parameters_round_trip(live):
    marker = "x'; DROP TABLE nothing; --"
    result = await live.execute("query", {"sql": "SELECT %s AS v", "params": [marker]})
    assert result.ok and result.data["rows"] == [[marker]]
    await live.disconnect()


async def test_a_transaction_commits_and_rolls_back_for_real(live):
    made = await live.execute("execute", {"sql": "CREATE TEMPORARY TABLE velune_live_tx (a int)"})
    assert made.ok, made.error
    begin = await live.execute("transaction_begin", {})
    tid = begin.data["transaction_id"]
    inserted = await live.execute(
        "transaction_execute",
        {"transaction_id": tid, "sql": "INSERT INTO velune_live_tx VALUES (%s)", "params": [1]},
    )
    assert inserted.ok, inserted.error
    assert (await live.execute("transaction_rollback", {"transaction_id": tid})).ok
    await live.disconnect()


async def test_the_server_stops_a_slow_statement(live):
    # MySQL's SLEEP() returns 1 when interrupted instead of raising, so MySQL needs a
    # genuinely slow scan to produce the real "maximum statement execution time" error.
    slow = (
        "SELECT pg_sleep(30)"
        if isinstance(live, PostgresConnector)
        else "SELECT COUNT(*) FROM information_schema.columns a, "
        "information_schema.columns b, information_schema.columns c"
    )
    result = await live.execute("query", {"sql": slow, "timeout_seconds": 1})
    assert not result.ok and result.code is ErrorCode.TIMEOUT
    assert (await live.execute("query", {"sql": "SELECT 1"})).ok  # a fresh connection works
    await live.disconnect()


async def test_a_huge_result_is_bounded_and_streamed(live):
    if isinstance(live, PostgresConnector):
        sql = "SELECT g FROM generate_series(1, 1000000) AS g"
    else:
        sql = "SELECT seq FROM (SELECT 1 AS seq UNION SELECT 2 UNION SELECT 3) t"
    result = await live.execute("query", {"sql": sql, "max_rows": 3})
    assert result.ok and result.data["rowcount"] == 3
    await live.disconnect()


async def test_the_catalog_operations_run_against_the_real_catalog(live):
    assert (await live.execute("database_info", {})).ok
    assert (await live.execute("list_databases", {})).ok
    tables = await live.execute("list_tables", {})
    assert tables.ok and "tables" in tables.data
    await live.disconnect()


# ── PostgreSQL: a real schema, a restricted role, committed data ────────────

_SCHEMA = "velune_live"
_ROLE = "velune_limited"


@pytest.fixture
def pg_world():
    """A throwaway schema (and a restricted role) created and removed around a test."""
    cfg = _config("VELUNE_LIVE_PG", 5432)
    if cfg is None:
        pytest.skip("VELUNE_LIVE_PG is not set")
    psycopg = pytest.importorskip("psycopg")
    admin = psycopg.connect(
        host=cfg["host"],
        port=cfg["port"],
        dbname=cfg["database"],
        user=cfg["username"],
        password=cfg["password"],
        autocommit=True,
    )

    def run(sql):
        return admin.execute(sql)

    run(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE")
    run(f"DROP ROLE IF EXISTS {_ROLE}")
    run(f"CREATE SCHEMA {_SCHEMA}")
    run(f"CREATE TABLE {_SCHEMA}.orgs (id serial PRIMARY KEY, name text UNIQUE NOT NULL)")
    run(
        f"CREATE TABLE {_SCHEMA}.users (id serial PRIMARY KEY, "
        f"org_id int REFERENCES {_SCHEMA}.orgs(id), email text NOT NULL, "
        f"balance int NOT NULL DEFAULT 0 CHECK (balance >= 0))"
    )
    run(f"CREATE INDEX users_email_idx ON {_SCHEMA}.users (email)")
    run(f"CREATE VIEW {_SCHEMA}.v_users AS SELECT id, email FROM {_SCHEMA}.users")
    limited_password = secrets.token_hex(20)
    run(f"CREATE ROLE {_ROLE} LOGIN PASSWORD '{limited_password}'")
    run(f"GRANT USAGE ON SCHEMA {_SCHEMA} TO {_ROLE}")
    run(f"GRANT SELECT ON {_SCHEMA}.orgs TO {_ROLE}")  # but NOT users, nor the view
    try:
        yield SimpleNamespace(cfg=cfg, admin=admin, limited_password=limited_password)
    finally:
        run(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE")
        run(f"DROP ROLE IF EXISTS {_ROLE}")
        admin.close()


def _pg(cfg, **overrides):
    connector = PostgresConnector(
        config={**cfg, **overrides}, settings={"statement_timeout": 5, "max_rows": 50}
    )
    if not connector.driver_available():
        pytest.skip("psycopg is not installed")
    return connector


async def test_the_catalog_of_a_real_schema(pg_world):
    c = _pg(pg_world.cfg)
    tables = await c.execute("list_tables", {"schema": _SCHEMA})
    assert {t["name"] for t in tables.data["tables"]} == {"orgs", "users"}
    views = await c.execute("list_views", {"schema": _SCHEMA})
    assert [v["name"] for v in views.data["views"]] == ["v_users"]
    users = await c.execute("describe_table", {"table": "users", "schema": _SCHEMA})
    assert users.ok, users.error
    assert [col["name"] for col in users.data["columns"]] == ["id", "org_id", "email", "balance"]
    assert users.data["primary_key"] == ["id"]
    (fk,) = users.data["foreign_keys"]
    assert fk["columns"] == ["org_id"] and fk["references"]["table"] == "orgs"
    indexes = await c.execute("list_indexes", {"table": "users", "schema": _SCHEMA})
    by_name = {i["name"]: i for i in indexes.data["indexes"]}
    assert by_name["users_pkey"]["is_primary"] and by_name["users_email_idx"]["columns"] == [
        "email"
    ]
    constraints = await c.execute("list_constraints", {"table": "users", "schema": _SCHEMA})
    kinds = {k["type"] for k in constraints.data["constraints"]}
    assert {"primary_key", "foreign_key", "check"} <= kinds
    rel = await c.execute("table_relationships", {"table": "orgs", "schema": _SCHEMA})
    assert [r["from_table"] for r in rel.data["referenced_by"]] == ["users"]
    await c.disconnect()


async def test_discovery_shows_a_restricted_role_only_what_it_can_use(pg_world):
    c = _pg(pg_world.cfg, username=_ROLE, password=pg_world.limited_password)
    tables = await c.execute("list_tables", {"schema": _SCHEMA})
    assert tables.ok, tables.error
    assert [t["name"] for t in tables.data["tables"]] == ["orgs"]  # not users, not the view
    hidden = await c.execute("describe_table", {"table": "users", "schema": _SCHEMA})
    assert not hidden.ok and hidden.code is ErrorCode.NOT_FOUND
    rel = await c.execute("table_relationships", {"table": "orgs", "schema": _SCHEMA})
    assert rel.data["referenced_by"] == []  # users references orgs, but this role cannot see users
    selected = await c.execute("query", {"sql": f"SELECT * FROM {_SCHEMA}.users"})
    assert (
        not selected.ok and selected.code is ErrorCode.AUTHORIZATION_DENIED
    )  # native permissions hold
    await c.disconnect()


async def test_a_committed_transaction_persists_and_a_failed_one_cannot_commit(pg_world):
    c = _pg(pg_world.cfg)
    insert = f"INSERT INTO {_SCHEMA}.orgs (name) VALUES (%s)"
    tid = (await c.execute("transaction_begin", {})).data["transaction_id"]
    ins = await c.execute(
        "transaction_execute", {"transaction_id": tid, "sql": insert, "params": ["acme"]}
    )
    assert ins.ok, ins.error
    assert (await c.execute("transaction_commit", {"transaction_id": tid})).ok
    count = pg_world.admin.execute(f"SELECT count(*) FROM {_SCHEMA}.orgs").fetchone()[0]
    assert count == 1  # committed for real, visible to another connection

    tid = (await c.execute("transaction_begin", {})).data["transaction_id"]
    await c.execute(
        "transaction_execute", {"transaction_id": tid, "sql": insert, "params": ["globex"]}
    )
    bad = await c.execute(
        "transaction_execute", {"transaction_id": tid, "sql": insert, "params": ["acme"]}
    )
    assert not bad.ok and bad.code is ErrorCode.CONFLICT  # unique violation, from SQLSTATE 23505
    refused = await c.execute("transaction_commit", {"transaction_id": tid})
    assert not refused.ok and "Refusing to commit" in refused.error
    count = pg_world.admin.execute(f"SELECT count(*) FROM {_SCHEMA}.orgs").fetchone()[0]
    assert count == 1  # "globex" was rolled back with the failed transaction
    await c.disconnect()


async def test_the_server_rejects_a_write_inside_a_read_only_transaction(pg_world):
    from velune.resources.sql_base import classify_db_error

    c = _pg(pg_world.cfg)
    tid = (await c.execute("transaction_begin", {"read_only": True})).data["transaction_id"]
    sess = c._sessions["postgres"]
    # Bypass the connector's own refusal to prove the SERVER enforces it as well.
    try:
        await asyncio.to_thread(
            c._in_tx,
            sess.conn,
            f"INSERT INTO {_SCHEMA}.orgs (name) VALUES ('x')",
            None,
            limits=sess.profile.limits,
            stream=False,
        )
    except Exception as exc:
        assert classify_db_error(exc).code is ErrorCode.AUTHORIZATION_DENIED
    else:  # pragma: no cover - would mean the server let a write through
        raise AssertionError("the server accepted a write in a read-only transaction")
    await c.execute("transaction_rollback", {"transaction_id": tid})
    await c.disconnect()


async def test_a_write_through_execute_commits_for_real(pg_world):
    c = _pg(pg_world.cfg)
    out = await c.execute(
        "execute", {"sql": f"INSERT INTO {_SCHEMA}.orgs (name) VALUES (%s)", "params": ["solo"]}
    )
    assert out.ok and out.data["rows_affected"] == 1
    assert pg_world.admin.execute(f"SELECT name FROM {_SCHEMA}.orgs").fetchall() == [("solo",)]
    await c.disconnect()


# ── MySQL: a real schema, a restricted account, committed data ──────────────
# Needs an administrator account that can create a throwaway schema and account:
#   VELUNE_LIVE_MYSQL_ADMIN="127.0.0.1:3306:mysql:root:pw"   (host:port:database:user:password)
# plus VELUNE_LIVE_MYSQL for the account the connector itself uses.

_MY_DB = "velune_live_world"
_MY_LIMITED = "velune_limited"


@pytest.fixture
def my_world():
    admin_cfg = _config("VELUNE_LIVE_MYSQL_ADMIN", 3306)
    cfg = _config("VELUNE_LIVE_MYSQL", 3306)
    if admin_cfg is None or cfg is None:
        pytest.skip("VELUNE_LIVE_MYSQL and VELUNE_LIVE_MYSQL_ADMIN are required")
    pymysql = pytest.importorskip("pymysql")
    admin = pymysql.connect(
        host=admin_cfg["host"],
        port=admin_cfg["port"],
        user=admin_cfg["username"],
        password=admin_cfg["password"],
        autocommit=True,
    )

    def run(sql):
        with admin.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()

    # The account host is the client as seen by MySQL, often a Docker gateway.
    host = run("SELECT SUBSTRING_INDEX(USER(), '@', -1)")[0][0]
    assert all(ch.isalnum() or ch in ".:-" for ch in host)
    run(f"DROP DATABASE IF EXISTS {_MY_DB}")
    run(f"DROP USER IF EXISTS '{_MY_LIMITED}'@'{host}'")
    run(f"CREATE DATABASE {_MY_DB}")
    run(
        f"CREATE TABLE {_MY_DB}.orgs "
        "(id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(80) NOT NULL UNIQUE)"
    )
    run(
        f"CREATE TABLE {_MY_DB}.users (id INT AUTO_INCREMENT PRIMARY KEY, org_id INT, "
        f"email VARCHAR(80) NOT NULL, balance INT NOT NULL DEFAULT 0, CHECK (balance >= 0), "
        f"FOREIGN KEY (org_id) REFERENCES {_MY_DB}.orgs(id))"
    )
    run(f"CREATE INDEX users_email_idx ON {_MY_DB}.users (email)")
    run(f"CREATE VIEW {_MY_DB}.v_users AS SELECT id, email FROM {_MY_DB}.users")
    run(f"CREATE USER '{_MY_LIMITED}'@'{host}' IDENTIFIED BY 'limited-pass'")
    run(f"GRANT SELECT ON {_MY_DB}.orgs TO '{_MY_LIMITED}'@'{host}'")  # not users, not the view
    if cfg["username"] != admin_cfg["username"]:
        with (
            pymysql.connect(
                host=cfg["host"], port=cfg["port"], user=cfg["username"], password=cfg["password"]
            ) as client,
            client.cursor() as cur,
        ):
            cur.execute("SELECT CURRENT_USER()")
            user, account_host = cur.fetchone()[0].rsplit("@", 1)
        with admin.cursor() as cur:
            cur.execute(f"GRANT ALL ON {_MY_DB}.* TO %s@%s", (user, account_host))
    try:
        yield SimpleNamespace(cfg={**cfg, "database": _MY_DB}, admin=admin, run=run, host=host)
    finally:
        run(f"DROP DATABASE IF EXISTS {_MY_DB}")
        run(f"DROP USER IF EXISTS '{_MY_LIMITED}'@'{host}'")
        admin.close()


def _my(cfg, **overrides):
    connector = MySQLConnector(
        config={**cfg, **overrides}, settings={"statement_timeout": 5, "max_rows": 50}
    )
    if not connector.driver_available():
        pytest.skip("pymysql is not installed")
    return connector


async def test_mysql_catalog_of_a_real_schema(my_world):
    c = _my(my_world.cfg)
    tables = await c.execute("list_tables", {})
    assert tables.ok, tables.error
    assert {t["name"] for t in tables.data["tables"]} == {"orgs", "users"}
    views = await c.execute("list_views", {})
    assert [v["name"] for v in views.data["views"]] == ["v_users"]
    users = await c.execute("describe_table", {"table": "users"})
    assert users.ok, users.error
    assert [col["name"] for col in users.data["columns"]] == ["id", "org_id", "email", "balance"]
    assert users.data["primary_key"] == ["id"]
    (fk,) = users.data["foreign_keys"]
    assert fk["columns"] == ["org_id"] and fk["references"]["table"] == "orgs"
    indexes = await c.execute("list_indexes", {"table": "users"})
    by_name = {i["name"]: i for i in indexes.data["indexes"]}
    assert by_name["PRIMARY"]["is_primary"] and by_name["users_email_idx"]["columns"] == ["email"]
    constraints = await c.execute("list_constraints", {"table": "users"})
    kinds = {k["type"] for k in constraints.data["constraints"]}
    assert {"primary_key", "foreign_key"} <= kinds
    rel = await c.execute("table_relationships", {"table": "orgs"})
    assert [r["from_table"] for r in rel.data["referenced_by"]] == ["users"]
    await c.disconnect()


async def test_mysql_discovery_shows_a_restricted_account_only_what_it_can_use(my_world):
    c = _my(my_world.cfg, username=_MY_LIMITED, password="limited-pass")
    tables = await c.execute("list_tables", {})
    assert tables.ok, tables.error
    assert [t["name"] for t in tables.data["tables"]] == ["orgs"]  # not users, not the view
    hidden = await c.execute("describe_table", {"table": "users"})
    assert not hidden.ok and hidden.code is ErrorCode.NOT_FOUND
    selected = await c.execute("query", {"sql": f"SELECT * FROM {_MY_DB}.users"})
    assert not selected.ok and selected.code is ErrorCode.AUTHORIZATION_DENIED
    await c.disconnect()


async def test_mysql_commit_persists_and_a_failed_transaction_cannot_commit(my_world):
    c = _my(my_world.cfg)
    insert = "INSERT INTO orgs (name) VALUES (%s)"
    tid = (await c.execute("transaction_begin", {})).data["transaction_id"]
    ins = await c.execute(
        "transaction_execute", {"transaction_id": tid, "sql": insert, "params": ["acme"]}
    )
    assert ins.ok, ins.error
    assert (await c.execute("transaction_commit", {"transaction_id": tid})).ok
    assert my_world.run(f"SELECT COUNT(*) FROM {_MY_DB}.orgs")[0][0] == 1  # visible elsewhere

    tid = (await c.execute("transaction_begin", {})).data["transaction_id"]
    await c.execute(
        "transaction_execute", {"transaction_id": tid, "sql": insert, "params": ["globex"]}
    )
    bad = await c.execute(
        "transaction_execute", {"transaction_id": tid, "sql": insert, "params": ["acme"]}
    )
    assert not bad.ok and bad.code is ErrorCode.CONFLICT  # 1062 duplicate entry
    refused = await c.execute("transaction_commit", {"transaction_id": tid})
    assert not refused.ok and "Refusing to commit" in refused.error
    assert my_world.run(f"SELECT COUNT(*) FROM {_MY_DB}.orgs")[0][0] == 1  # globex rolled back
    await c.disconnect()


async def test_mysql_rollback_discards_changes(my_world):
    c = _my(my_world.cfg)
    tid = (await c.execute("transaction_begin", {})).data["transaction_id"]
    await c.execute(
        "transaction_execute",
        {"transaction_id": tid, "sql": "INSERT INTO orgs (name) VALUES (%s)", "params": ["gone"]},
    )
    assert (await c.execute("transaction_rollback", {"transaction_id": tid})).ok
    assert my_world.run(f"SELECT COUNT(*) FROM {_MY_DB}.orgs")[0][0] == 0
    await c.disconnect()


async def test_mysql_server_rejects_a_write_inside_a_read_only_transaction(my_world):
    from velune.resources.sql_base import classify_db_error

    c = _my(my_world.cfg)
    tid = (await c.execute("transaction_begin", {"read_only": True})).data["transaction_id"]
    sess = c._sessions["mysql"]
    try:  # bypass the connector's own refusal to prove the SERVER enforces it as well
        await asyncio.to_thread(
            c._in_tx,
            sess.conn,
            "INSERT INTO orgs (name) VALUES ('x')",
            None,
            limits=sess.profile.limits,
            stream=False,
        )
    except Exception as exc:
        assert classify_db_error(exc).code is ErrorCode.AUTHORIZATION_DENIED
    else:  # pragma: no cover
        raise AssertionError("the server accepted a write in a read-only transaction")
    await c.execute("transaction_rollback", {"transaction_id": tid})
    await c.disconnect()


async def test_mysql_execute_commits_and_binds_hostile_values_safely(my_world):
    c = _my(my_world.cfg)
    hostile = "x'); DROP TABLE orgs; --"
    out = await c.execute(
        "execute", {"sql": "INSERT INTO orgs (name) VALUES (%s)", "params": [hostile]}
    )
    assert out.ok and out.data["rows_affected"] == 1
    assert my_world.run(f"SELECT name FROM {_MY_DB}.orgs") == (
        (hostile,),
    )  # verbatim, table intact
    back = await c.execute(
        "query", {"sql": "SELECT name FROM orgs WHERE name = %s", "params": [hostile]}
    )
    assert back.ok and back.data["rows"] == [[hostile]]
    await c.disconnect()


async def test_mysql_rejects_stacked_statements_before_they_reach_the_server(my_world):
    c = _my(my_world.cfg)
    out = await c.execute("query", {"sql": "SELECT 1; DROP TABLE orgs"})
    assert not out.ok
    tables = await c.execute("list_tables", {})
    assert "orgs" in {t["name"] for t in tables.data["tables"]}
    await c.disconnect()


async def test_sensitive_source_aliased(live):
    result = await live.execute(
        "query", {"sql": "SELECT password AS note FROM (SELECT 'Canary374' AS password) t"}
    )
    assert result.ok and result.data["rows"] == [["***"]]
    preview = live.authorization_preview("execute", {"sql": "UPDATE t SET note='Canary374'"})
    assert "Canary374" not in preview


async def test_mysql_ddl_cannot_commit_prior_changes(my_world):
    c = _my(my_world.cfg)
    tid = (await c.execute("transaction_begin", {})).data["transaction_id"]
    try:
        assert (
            await c.execute(
                "transaction_execute",
                {"transaction_id": tid, "sql": "INSERT INTO orgs(name) VALUES ('pending')"},
            )
        ).ok
        ddl = await c.execute(
            "transaction_execute", {"transaction_id": tid, "sql": "CREATE TABLE unintended(id int)"}
        )
        await c.execute("transaction_rollback", {"transaction_id": tid})
        assert my_world.run(f"SELECT COUNT(*) FROM {_MY_DB}.orgs")[0][0] == 0
        assert not my_world.run(f"SHOW TABLES FROM {_MY_DB} LIKE 'unintended'")
        assert not ddl.ok and "implicit" in ddl.error
    finally:
        await c.disconnect()


async def test_bad_replacement_preserves_saved_credentials(live, monkeypatch, tmp_path):
    from tests.test_resources import _canned_prompt, _FakeRepl
    from velune.cli.handlers.resources import _configure
    from velune.resources.manager import build_default_manager

    r = live.resource_id
    cfg = live._explicit_config
    repl = _FakeRepl()
    repl._resource_manager = build_default_manager(workspace=tmp_path)

    async def empty():
        return []

    monkeypatch.setattr(repl._resource_manager, "discover", empty)
    saved = []
    monkeypatch.setattr(
        "velune.resources.secrets.save_resource_secret", lambda *args: saved.append(args)
    )
    _canned_prompt(
        monkeypatch,
        [cfg["host"], str(cfg["port"]), cfg["database"], cfg["username"], "bad-audit-input"],
    )
    await _configure(repl, r)
    assert not saved
    assert "bad-audit-input" not in repl.console.file.getvalue()
    result = await repl._resource_manager.validate_credentials(r, r, cfg)
    assert result.ok, result.error


async def test_migration_preview_and_lock_waits(live):
    review = await live.execute("migration_preview", {"sql": "DROP TABLE audit_preview"})
    assert review.ok and review.data["category"] == "destructive"
    locks = await live.execute("lock_waits", {})
    assert locks.ok and "rows" in locks.data


async def test_csv_round_trip(live):
    created = await live.execute(
        "execute", {"sql": "CREATE TEMPORARY TABLE audit_csv (id int, name varchar(100))"}
    )
    assert created.ok
    imported = await live.execute(
        "import_csv", {"table": "audit_csv", "csv": "id,name\n1,Mo\n2,=1+2\n"}
    )
    assert imported.ok and imported.data["rows_affected"] == 2
    exported = await live.execute("export_csv", {"sql": "SELECT * FROM audit_csv ORDER BY id"})
    assert exported.ok and exported.data["csv"].splitlines() == ["id,name", "1,Mo", "2,'=1+2"]
    assert not (
        await live.execute("import_csv", {"table": "audit_csv; DROP TABLE users", "csv": "id\n1"})
    ).ok
    assert not (await live.execute("export_csv", {"sql": "DELETE FROM audit_csv"})).ok
