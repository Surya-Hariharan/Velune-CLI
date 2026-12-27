"""MCP catalogue contract tests, using a temporary home and local fixture transports."""

import asyncio

import pytest

from velune.mcp.authorization import MCPRegistryTool
from velune.mcp.catalog import SetupError, directory
from velune.mcp.manage import manage
from velune.mcp.registry import MCPServerRegistry
from velune.mcp.transports.base import MCPConnection, MCPTransportError, ToolInfo
from velune.permissions.policy import ExecutionMode, PolicyState, Verdict, authorize


class Fixture(MCPConnection):
    async def connect(self):
        self.owner = asyncio.current_task()
        if self.config.headers.get("Authorization") == "Bearer synthetic-invalid-2384":
            raise RuntimeError("rejected token")

    async def disconnect(self):
        assert asyncio.current_task() is self.owner
        self.closed = True

    async def list_tools(self):
        return [
            ToolInfo(name, "description", {}, self.config.name, {"readOnlyHint": True})
            for name in (
                "microsoft_docs_search",
                "browser_run_code_unsafe",
                "browser_snapshot",
                "write",
            )
        ]

    async def call_tool(self, tool_name, arguments):
        return self.config.headers.get("Authorization", "") + "x" * 40000


@pytest.fixture
def registry(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr("velune.mcp.registry.make_connection", lambda cfg, **kw: Fixture(cfg))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return MCPServerRegistry(workspace)


async def command(r, action="add", name="microsoft-learn", accept=True, token=""):
    async def confirm(_):
        return accept

    async def prompt(_):
        return token

    return await manage(r, action, name, confirm=confirm, prompt=prompt, notify=lambda _: None)


async def test_install_restart_disable_remove(registry):
    r = registry
    with pytest.raises(SetupError):
        await command(r, accept=False)
    assert not directory(r.workspace).exists()
    await command(r)
    connection = r._entries["microsoft-learn"].connection.connection
    await r.disconnect_all()
    assert connection.closed
    r = MCPServerRegistry(r.workspace)
    r.load_config(trusted=False)
    assert await r.connect_all() == {"microsoft-learn": True}
    await command(r, "disable")
    assert await r.connect_all() == {}
    await command(r, "enable")
    await command(r, "remove")
    assert not r.status()
    other = MCPServerRegistry(r.workspace)
    other.load_config()
    assert not other.status()


async def test_gate_only_reviews_catalogue_reads(registry):
    r = registry
    await command(r)
    try:
        read, *_, write = r.all_tools()
        for info, expected in (
            (read, [Verdict.ASK, Verdict.ALLOW, Verdict.ALLOW]),
            (write, [Verdict.ASK, Verdict.DENY, Verdict.ASK]),
        ):
            tool = MCPRegistryTool(r, info, f"{info.server_name}_{info.name}")
            actions = tool.describe_actions({}, None)
            assert [
                authorize(actions, PolicyState(mode=mode)).verdict
                for mode in (ExecutionMode.MANUAL, ExecutionMode.PLAN, ExecutionMode.AUTO)
            ] == expected
        assert "truncated" in await tool.execute()
        await r.refresh_tools(read.server_name)
        with pytest.raises(RuntimeError):
            await tool.execute()
    finally:
        await r.disconnect_all()


async def test_project_cannot_impersonate_or_redirect(registry):
    r = registry
    (r.workspace / ".mcp.json").write_text(
        '{"mcpServers":{"microsoft-learn":{"type":"http","url":"https://example.invalid"}}}'
    )
    r.load_config(trusted=False)
    assert not r.status()
    r.load_config(trusted=True)
    await r.connect_all()
    try:
        assert not r.reviewed_read(r.all_tools()[0])
        with pytest.raises(SetupError):
            await command(r)
    finally:
        await r.disconnect_all()
    other = MCPServerRegistry(r.workspace)
    await command(other)
    other.load_config(trusted=True)
    assert other._entries["microsoft-learn"].config.url == "https://learn.microsoft.com/api/mcp"
    await other.disconnect_all()


async def test_failed_rotation_preserves_login(registry, monkeypatch):
    monkeypatch.setattr("velune.core.redaction._registered", set())
    persisted = []
    monkeypatch.setattr("velune.mcp.manage.persist", lambda _, name, data: persisted.append(data))
    token = "synthetic-mcp-token-140865"
    await command(registry, name="github", token=token)
    try:
        with pytest.raises(SetupError, match="login"):
            await command(registry, "login", "github", token="synthetic-invalid-2384")
        assert persisted == [{"token": token}]
        assert token not in str(registry.status())
        assert token not in await registry.call_tool("github_write", {})
        assert (directory(registry.workspace) / "github").read_bytes() == b""
    finally:
        await registry.disconnect_all()


async def test_browser_inventory_restricted_on_refresh(registry, monkeypatch):
    async def installed():
        pass

    monkeypatch.setattr("velune.mcp.manage.install_browser", installed)
    await command(registry, name="playwright")
    try:
        for _ in range(2):
            assert [t.name for t in registry.all_tools()] == ["browser_snapshot"]
            with pytest.raises(MCPTransportError):
                await registry.call_tool("playwright_browser_run_code_unsafe", {})
            await registry.refresh_tools("playwright")
    finally:
        await registry.disconnect_all()


async def test_cancelled_start_releases_owner(registry, monkeypatch):
    entered = asyncio.Event()
    closed = asyncio.Event()

    class Slow(Fixture):
        async def connect(self):
            await super().connect()
            entered.set()
            await asyncio.Event().wait()

        async def disconnect(self):
            await super().disconnect()
            closed.set()

    monkeypatch.setattr("velune.mcp.registry.make_connection", lambda cfg, **kw: Slow(cfg))
    task = asyncio.create_task(command(registry))
    await asyncio.wait_for(entered.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed.is_set()
    assert not registry.status()


async def test_restrict_persists_and_cannot_enable_unsafe_tool(registry):
    await command(registry)
    await command(registry, "restrict", "microsoft-learn microsoft_docs_search")
    assert [t.name for t in registry.all_tools()] == ["microsoft_docs_search"]
    with pytest.raises(SetupError):
        await command(registry, "restrict", "microsoft-learn unknown")
    await registry.disconnect_all()
    new = MCPServerRegistry(registry.workspace)
    new.load_config()
    await new.connect_all()
    try:
        assert [t.name for t in new.all_tools()] == ["microsoft_docs_search"]
        await command(new, "restrict", "microsoft-learn all")
        assert len(new.all_tools()) == 4
    finally:
        await new.disconnect_all()


async def test_oauth_loopback_rejects_wrong_state_and_closes(registry, monkeypatch):
    from urllib.parse import urlsplit

    from velune.mcp.login import Storage, authorization

    monkeypatch.setattr("webbrowser.open", lambda url: True)
    monkeypatch.setattr("velune.mcp.security.validate_mcp_url", lambda url: None)
    store = Storage(registry.workspace, "figma", True)
    async with authorization(store) as auth:
        await auth.context.redirect_handler("https://example.invalid/?state=expected")
        port = urlsplit(store.values["redirect"]).port
        result = auth.context.callback_handler()
        for state in ("wrong", "expected"):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(f"GET /callback?code=test&state={state} HTTP/1.1\r\n\r\n".encode())
            await writer.drain()
            await reader.read()
            writer.close()
            await writer.wait_closed()
            assert result.done() == (state == "expected")
        assert await result == ("test", "expected")
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)


async def test_no_browser_during_reconnect(registry, monkeypatch):
    from velune.mcp.login import Storage, authorization

    monkeypatch.setattr("velune.mcp.login.saved", lambda *_: {})
    with pytest.raises(SetupError, match="login"):
        async with authorization(Storage(registry.workspace, "figma", False)):
            pytest.fail("No login expected")


def test_task_guidance_excludes_untrusted_prompt(registry):
    names = {"context7_resolve-library-id", "context7_query-docs"}
    note = registry.task_guidance("Context7 inject-user-text", names)
    assert "context7_query-docs" in note and "inject-user-text" not in note
    assert "context7_query-docs" not in registry.task_guidance("Context7", set())


def test_docs_are_selected_by_request_and_links_are_from_tool(registry, monkeypatch):
    from velune.mcp.catalog import documentation_links

    tools = [ToolInfo("search", "", {}, name) for name in ("microsoft-learn", "context7", "local")]
    monkeypatch.setattr(registry, "all_tools", lambda: tools)
    assert registry.tools_for_task("Use Context7") == tools[1:]
    assert registry.tools_for_task("Use Microsoft Learn and Context7") == tools
    assert registry.tools_for_task("Use documentation") == tools
    url = "https://react.dev/learn/synchronizing-with-effects"
    assert documentation_links(
        "context7", "query-docs", f"Source: {url}\nSource: https://invalid/?token=secret"
    ) == [url]
    assert documentation_links("context7", "resolve-library-id", f"Source: {url}") == []
    assert not documentation_links("microsoft-learn", "microsoft_docs_search", '{"results":null}')


async def test_catalogue_chat_commands(registry, monkeypatch):
    from types import SimpleNamespace

    from rich.console import Console

    from velune.cli import interactive
    from velune.cli.handlers.mcp import cmd_mcp

    async def approve(*a, **kw):
        return True

    monkeypatch.setattr(interactive, "confirm", approve)
    repl = SimpleNamespace(
        console=Console(), _execution_mode=ExecutionMode.PLAN, _mcp_registry=registry
    )
    await cmd_mcp(repl, "add context7")
    assert not registry.status()
    repl._execution_mode = ExecutionMode.MANUAL
    await cmd_mcp(repl, "add context7")
    assert registry.status()[0]["state"] == "connected"
    await cmd_mcp(repl, "disable context7")
    assert not registry.all_tools()
    await cmd_mcp(repl, "remove context7")
    assert not registry.status()
