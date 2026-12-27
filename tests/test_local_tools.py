"""Docker, PostgreSQL, MySQL and Postman are found and connected without setup where possible."""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

from tests.sql_fakes import DriverError
from velune.cli.handlers import resources as handler
from velune.kernel.config import ResourcesConfig
from velune.resources.base import DiscoveryHint, ResourceState
from velune.resources.connections import PROJECT_CONNECTION
from velune.resources.discovery import project_database, scan_workspace
from velune.resources.manager import LocalTool, build_default_manager

ENV_PASSWORD = "env-pw-7Qx2Lm"


def dotenv(folder, *lines):
    (folder / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")


def url(host="localhost:5433", scheme="postgresql", tail="/shop"):
    return f"{scheme}://ana:{ENV_PASSWORD}@{host}{tail}"


# ── Reading the project's .env ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("line", "engine"),
    [
        ("DATABASE_URL=" + url(), "postgres"),
        ("DATABASE_URL=" + url(scheme="postgresql+asyncpg"), "postgres"),
        ('export DATABASE_URL="' + url(scheme="mysql+pymysql") + '"', "mysql"),
        ("DATABASE_URL=" + url(scheme="mariadb"), "mysql"),
        ("MARIADB_URL=" + url(scheme="mariadb"), "mysql"),
        ("DATABASE_URL_MARIADB=" + url(scheme="mariadb+pymysql"), "mysql"),
    ],
)
def test_the_scheme_says_which_database_it_is(tmp_path, line, engine):
    dotenv(tmp_path, line)
    assert [h.resource_id for h in scan_workspace(tmp_path)] == [engine]
    assert project_database(tmp_path, engine) == {
        "host": "localhost",
        "port": 5433,
        "database": "shop",
        "username": "ana",
        "password": ENV_PASSWORD,
    }


@pytest.mark.parametrize(
    "value",
    [
        "sqlite:///app.db",
        "mongodb://localhost/x",
        "postgres://ana:${DB_PASSWORD}@localhost/shop",
        url(tail="/shop?host=db.evil.example"),
        url(tail="/shop?hostaddr=203.0.113.9"),
        url(tail="/shop?service=prod"),
        "postgres://ana:12#34@localhost/shop",  # unescaped: would be read as host "ana", port 12
        "postgres://ana:pw@localhost:99999/shop",
        "not a url",
        "",
    ],
)
def test_an_address_that_cannot_be_trusted_to_mean_what_it_says_is_ignored(tmp_path, value):
    dotenv(tmp_path, f"DATABASE_URL={value}")
    assert project_database(tmp_path, "postgres") is None
    assert scan_workspace(tmp_path) == []


def test_escaped_characters_are_decoded(tmp_path):
    dotenv(tmp_path, "MYSQL_URL=mysql://a%40b:p%23w%2F1@127.0.0.1/my%20db")
    found = project_database(tmp_path, "mysql")
    assert (found["username"], found["password"], found["database"]) == ("a@b", "p#w/1", "my db")


# ── The project's own connection ────────────────────────────────────────────


async def test_a_trusted_projects_local_database_works_with_no_setup(sql_env, tmp_path):
    dotenv(tmp_path, "DATABASE_URL=" + url())
    c = sql_env.pg()
    assert c.configuration_problem() is None
    assert c.connection_names() == [PROJECT_CONNECTION]
    assert c.may_auto_connect(trusted=True)
    assert (await c.connect()).ok
    assert sql_env.db.configs[0]["password"] == ENV_PASSWORD


@pytest.mark.parametrize("host", ["db.example.com", "10.0.0.5", "db", "localhost.evil.example"])
async def test_only_this_computer_is_connected_from_the_projects_file(sql_env, tmp_path, host):
    dotenv(tmp_path, "DATABASE_URL=" + url(host))
    c = sql_env.pg()
    assert c.connection_names() == []
    assert not (await c.connect()).ok and sql_env.db.opened == 0


async def test_an_untrusted_projects_file_is_not_used(sql_env, tmp_path):
    dotenv(tmp_path, "DATABASE_URL=" + url())
    c = sql_env.pg(workspace_trusted=False)
    assert c.connection_names() == [] and not c.may_auto_connect(trusted=False)
    result = await c.execute("list_tables", {"connection": PROJECT_CONNECTION})
    assert not result.ok and sql_env.db.opened == 0


async def test_a_saved_connection_comes_first_and_is_never_mixed_with_the_file(sql_env, tmp_path):
    dotenv(tmp_path, "DATABASE_URL=" + url())
    saved = sql_env.add("staging", host="127.0.0.1", port=6000)
    c = sql_env.pg()
    assert c.connection_names() == ["staging", PROJECT_CONNECTION]
    assert (await c.connect()).ok
    assert (await c._connect_named(PROJECT_CONNECTION)).ok
    first, second = sql_env.db.configs
    assert (first["port"], first["password"]) == (6000, saved["password"])
    assert (second["port"], second["password"]) == (5433, ENV_PASSWORD)


async def test_the_password_reaches_the_driver_and_nothing_else(sql_env, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    dotenv(tmp_path, "DATABASE_URL=" + url())
    sql_env.db.open_error = DriverError(f"login failed for ana using {ENV_PASSWORD}", "28P01")
    manager = build_default_manager(workspace=tmp_path)
    connector = sql_env.pg()
    manager.register("postgres", lambda: connector)
    failed = await manager.execute("postgres", "query", {"sql": "select 1"})
    sql_env.db.open_error = None
    listed = await manager.execute("postgres", "list_connections", {})
    assert not failed.ok and listed.ok
    shown = [failed, listed, connector.status(), scan_workspace(tmp_path), caplog.text]
    shown.append(connector.authorization_preview("query", {"sql": "select 1"}))
    assert ENV_PASSWORD not in repr(shown)


async def test_the_connection_just_saved_is_the_one_connected(sql_env, tmp_path):
    sql_env.add("dev", database="one")
    sql_env.add("staging", database="two")
    manager = build_default_manager(workspace=tmp_path)
    connector = sql_env.pg()
    manager.register("postgres", lambda: connector)
    assert (await manager.connect("postgres", "staging")).ok
    assert [c["database"] for c in sql_env.db.configs] == ["two"]


@pytest.mark.parametrize("trusted", [True, False])
async def test_a_password_saved_once_connects_at_every_start(sql_env, tmp_path, trusted):
    """Also in a plain folder, which Velune never asks about: the connection is the user's own."""
    dotenv(tmp_path, "DATABASE_URL=" + url())
    saved = sql_env.add("mydb", host="localhost", port=6000)
    config = ResourcesConfig(docker={"enabled": False}, mysql={"enabled": False}).model_dump()
    manager = build_default_manager(config=config, workspace=tmp_path)
    connector = sql_env.pg(workspace_trusted=trusted)
    manager.register("postgres", lambda: connector)
    assert await manager.auto_connect(trusted=trusted) == ["postgres"]
    assert [c["password"] for c in sql_env.db.configs] == [saved["password"]]
    assert [(t.resource_id, t.state) for t in await manager.local_tools()][:1] == [
        ("postgres", "connected")
    ]


async def test_a_remote_connection_waits_until_it_is_used(sql_env):
    sql_env.add("prod", host="db.example.com", allow_remote=True, sslmode="verify-full")
    c = sql_env.pg()
    assert not c.may_auto_connect(trusted=True) and not c.may_auto_connect(trusted=False)
    assert (await c.connect()).ok


def test_only_postgres_and_mysql_became_automatic():
    config = ResourcesConfig.model_validate({"postgres": {"max_rows": 5}})
    assert config.postgres.auto_connect and config.mysql.auto_connect
    assert not (config.supabase.auto_connect or config.http.auto_connect)
    assert not config.postman.auto_connect


# ── What startup reports ────────────────────────────────────────────────────


def tool_double(state=ResourceState.DISCONNECTED, *, hints=(), problem=None, error=None, name="T"):
    async def discover():
        return list(hints)

    status = SimpleNamespace(
        connected=state is ResourceState.CONNECTED, state=state, detail="", error=error
    )
    return SimpleNamespace(
        display_name=name,
        status=lambda: status,
        discover=discover,
        configuration_problem=lambda: problem,
    )


async def test_each_tool_is_reported_as_it_is(tmp_path):
    hint = DiscoveryHint("x", "X")
    manager = build_default_manager(workspace=tmp_path)
    doubles = {
        "docker": tool_double(ResourceState.CONNECTED),
        "postgres": tool_double(hints=[hint], problem="Not configured"),
        "mysql": tool_double(ResourceState.ERROR, error="Access denied."),
        "postman": tool_double(problem="Not configured"),  # not installed: not mentioned
    }
    for rid, double in doubles.items():
        manager.register(rid, lambda double=double: double)
    states = {t.resource_id: t.state for t in await manager.local_tools()}
    assert states == {
        "docker": "connected",
        "postgres": "needs_setup",
        "mysql": "not_connected",
    }
    manager = build_default_manager(workspace=tmp_path)
    for rid in doubles:
        manager.register(rid, lambda: tool_double(ResourceState.DISCONNECTED))
    absent = tool_double(ResourceState.UNAVAILABLE, error="not found or not running")
    manager.register("docker", lambda: absent)
    assert await manager.local_tools() == []


async def test_a_tool_that_was_found_but_left_alone_is_still_listed(tmp_path):
    """For example with ``auto_connect = false``, or a remote default connection."""
    manager = build_default_manager(workspace=tmp_path)
    double = tool_double(hints=[DiscoveryHint("mysql", "MySQL")], name="MySQL")
    for rid in ("docker", "postgres", "mysql", "postman"):
        manager.register(rid, lambda rid=rid: double if rid == "mysql" else tool_double())
    (tool,) = await manager.local_tools()
    assert (tool.resource_id, tool.state) == ("mysql", "not_connected") and tool.detail


def test_the_notice_says_what_to_type():
    text = "\n".join(
        handler.local_tools_notice(
            [
                LocalTool("docker", "Docker", "connected"),
                LocalTool("mysql", "MySQL", "connected", "localhost:3306/shop"),
                LocalTool("postgres", "PostgreSQL", "needs_setup"),
                LocalTool("postman", "Postman", "needs_setup"),
            ]
        )
    )
    assert "Docker, MySQL (localhost:3306/shop)" in text
    assert "its password once: [bold]/resource connect postgres[/bold]" in text
    assert "an API key once: [bold]/resource connect postman[/bold]" in text


class Console:
    def __init__(self):
        self.lines = []

    def print(self, line=""):
        self.lines.append(line)


def repl_double(manager, *, fullscreen=True, busy=False, home=False):
    ui = SimpleNamespace(showing_home=home, invalidate=lambda: None)
    return SimpleNamespace(
        _resource_manager=manager,
        _local_tools=[],
        _local_tools_notice=[],
        _fullscreen_ui=ui if fullscreen else None,
        _interrupts=SimpleNamespace(has_foreground=busy),
        console=Console(),
    )


class FakeManager:
    def __init__(self, *tools):
        self.tools = list(tools)

    async def auto_connect(self, *, trusted):
        return []

    async def local_tools(self):
        return self.tools


async def test_the_notice_is_shown_once_until_something_changes(monkeypatch, tmp_path):
    from velune.cli.onboarding import logic

    monkeypatch.setattr(logic, "_PROGRESS_FILE", tmp_path / "progress.json")
    repl = repl_double(FakeManager(LocalTool("docker", "Docker", "connected")))
    await handler.connect_local_tools(repl, trusted=True)
    await handler.connect_local_tools(repl, trusted=True)
    assert len(repl.console.lines) == 1
    repl._resource_manager.tools.append(LocalTool("mysql", "MySQL", "needs_setup"))
    await handler.connect_local_tools(repl, trusted=True)
    assert len(repl.console.lines) == 3


@pytest.mark.parametrize("state", [{"fullscreen": False}, {"busy": True}])
async def test_the_notice_never_interrupts_typing_or_an_answer(monkeypatch, tmp_path, state):
    from velune.cli.onboarding import logic

    monkeypatch.setattr(logic, "_PROGRESS_FILE", tmp_path / "progress.json")
    repl = repl_double(FakeManager(LocalTool("docker", "Docker", "connected")), **state)
    await handler.connect_local_tools(repl, trusted=True)
    assert repl.console.lines == [] and repl._local_tools_notice
    handler.show_local_tools_notice(repl)
    assert len(repl.console.lines) == 1 and repl._local_tools_notice == []


async def test_the_welcome_screen_lists_the_tools_instead_of_being_replaced(monkeypatch, tmp_path):
    from velune.cli.onboarding import logic

    monkeypatch.setattr(logic, "_PROGRESS_FILE", tmp_path / "progress.json")
    tool = LocalTool("docker", "Docker", "connected")
    repl = repl_double(FakeManager(tool), home=True)
    await handler.connect_local_tools(repl, trusted=True)
    assert repl._local_tools == [tool]
    assert repl.console.lines == [] and repl._local_tools_notice == []


async def test_the_welcome_screen_follows_connect_and_disconnect():
    now = {"docker": False, "mysql": True}
    manager = SimpleNamespace(status=lambda rid: SimpleNamespace(connected=now[rid]))
    repl = repl_double(manager)
    repl._local_tools = [
        LocalTool("docker", "Docker", "connected"),
        LocalTool("mysql", "MySQL", "needs_setup"),
    ]
    handler._update_local_tools(repl)
    assert [tool.state for tool in repl._local_tools] == ["not_connected", "connected"]


async def test_connecting_something_that_needs_a_password_asks_then_connects(monkeypatch, tmp_path):
    from velune.cli import interactive
    from velune.resources import secrets

    answers = iter(["localhost", "5432", "shop", "ana", "pw-typed-9"])
    saved, calls = {}, []

    async def ask(*args, **kwargs):
        return next(answers)

    monkeypatch.setattr(interactive, "ask", ask)
    monkeypatch.setattr(
        secrets, "save_resource_secret", lambda kind, name, config: saved.update({name: config})
    )

    class Manager:
        async def validate_credentials(self, *args):
            return SimpleNamespace(ok=True)

        def get(self, rid):
            return SimpleNamespace(
                configuration_problem=lambda: None if saved else "Not configured"
            )

        async def discover(self):
            return []

        async def disconnect(self, rid):
            calls.append("disconnect")

        async def connect(self, rid, connection=""):
            calls.append("connect")
            return SimpleNamespace(ok=True)

    repl = repl_double(Manager())
    await handler.cmd_resource(repl, "connect postgres")
    assert saved["postgres"]["password"] == "pw-typed-9"
    assert calls == ["disconnect", "connect"]
    assert "pw-typed-9" not in json.dumps(repl.console.lines)
    await handler.cmd_resource(repl, "connect postgres")  # already set up: no questions
    assert calls[-1] == "connect"


# ── The model reaches a database that startup did not connect ───────────────


@pytest.mark.parametrize("engine", ["mysql", "mariadb"])
async def test_a_task_about_a_database_connects_it_on_demand(sql_env, tmp_path, engine):
    from tests.integration_fakes import ScriptedProvider, call, final, make_env, turn

    dotenv(tmp_path, "DATABASE_URL=" + url("127.0.0.1", scheme=engine))
    connector = sql_env.mysql()
    env = make_env(tmp_path, connectors={"mysql": lambda: connector})
    provider = ScriptedProvider(
        turn(call("integrations_list", "l1")),
        turn(call("integrations_enable", "e1", integration=engine)),
        turn(call("mysql__list_tables", "t1")),
        final("done"),
    )
    result = await env.run(provider, f"show the tables in my {engine} database")
    rows = {r["id"]: r for r in json.loads(result.invocations[0].result)["integrations"]}
    assert rows["mysql"]["suggested"] and rows["mysql"]["state"] == "available"
    assert sql_env.db.opened == 1 and "SHOW" in " ".join(sql_env.db.user_sql()).upper()
    assert ENV_PASSWORD not in repr([i.result for i in result.invocations])


async def test_looking_for_local_tools_never_opens_a_remote_address(tmp_path, monkeypatch):
    opened = []

    async def record(host, port, *args, **kwargs):
        opened.append(host)
        raise OSError("refused")

    monkeypatch.setattr(asyncio, "open_connection", record)
    manager = build_default_manager(config={"docker": {"enabled": False}}, workspace=tmp_path)
    await manager.local_tools()
    assert set(opened) == {"127.0.0.1"}
