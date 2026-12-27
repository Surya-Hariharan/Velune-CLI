import asyncio
from unittest.mock import patch

import pytest

from velune.mcp.client import VeluneMCPClient
from velune.mcp.registry import MCPServerRegistry
from velune.mcp.transports.base import ServerConfig, TransportType


class MockDelayConnection:
    def __init__(self, delay=20.0):
        self.delay = delay

    async def connect(self):
        await asyncio.sleep(self.delay)

    async def list_tools(self):
        await asyncio.sleep(self.delay)
        return []

    async def list_resources(self):
        await asyncio.sleep(self.delay)
        return []

    async def call_tool(self, name, args):
        await asyncio.sleep(self.delay)
        return "Delayed"


async def _timeout_without_awaiting(coro, *args, **kwargs):
    """Stand-in for `asyncio.wait_for` in these tests.

    Patching `asyncio.wait_for` with a bare `side_effect=asyncio.TimeoutError`
    intercepts the call before the real `wait_for` ever touches its coroutine
    argument (e.g. `conn.connect()`), so that coroutine object is created but
    never awaited or closed — hence "coroutine was never awaited". Real
    `wait_for` always schedules/cancels the coroutine it's given; this closes
    it too, just without waiting out `delay`, so the warning reflects a test
    mocking gap rather than a real asyncio bug in the client/registry code.
    """
    coro.close()
    raise asyncio.TimeoutError


@pytest.mark.asyncio
async def test_mcp_client_connect_timeout():
    client = VeluneMCPClient("http://mock", "mock_server")

    with patch("velune.mcp.client.make_connection", return_value=MockDelayConnection(20.0)):
        with pytest.raises(RuntimeError, match="handshake timed out"):
            # Mock wait_for to trigger timeout immediately
            with patch("asyncio.wait_for", side_effect=_timeout_without_awaiting):
                await client.connect()


@pytest.mark.asyncio
async def test_mcp_registry_timeout():
    registry = MCPServerRegistry()
    config = ServerConfig(name="mock_server", url="http://mock", transport=TransportType.SSE)
    registry.register(config)

    with patch("velune.mcp.registry.make_connection", return_value=MockDelayConnection(20.0)):
        with patch("asyncio.wait_for", side_effect=_timeout_without_awaiting):
            success = await registry.connect("mock_server")
            assert success is False

            entry = registry._entries["mock_server"]
            assert entry.state == "error"
            assert "timed out" in entry.error


@pytest.mark.asyncio
async def test_mcp_registry_call_tool_timeout():
    registry = MCPServerRegistry()
    config = ServerConfig(name="mock_server", url="http://mock", transport=TransportType.SSE)
    registry.register(config)

    entry = registry._entries["mock_server"]
    entry.state = "connected"
    entry.connection = MockDelayConnection(20.0)
    registry._tool_to_server["mock_server_test_tool"] = "mock_server"

    with patch("asyncio.wait_for", side_effect=_timeout_without_awaiting):
        from velune.mcp.transports.base import MCPTransportError

        with pytest.raises(MCPTransportError, match="timed out"):
            await registry.call_tool("mock_server_test_tool", {})

        assert entry.state == "error"
        assert entry.error == "Tool execution timed out."


async def test_refresh_does_not_publish_results_after_disconnect():
    from unittest.mock import AsyncMock

    registry = MCPServerRegistry()
    registry.register(ServerConfig(name="demo", url="http://mock", transport=TransportType.SSE))
    entry = registry._entries["demo"]
    entry.state = "connected"
    conn = AsyncMock()
    entry.connection = conn
    conn.list_tools.return_value = []

    async def disconnected():
        await registry.disconnect("demo")
        return ["stale"]

    conn.list_resources.side_effect = disconnected
    assert not await registry.refresh_tools("demo")
    assert entry.resources == [] and not entry.is_connected


async def test_refresh_times_out_without_erasing_working_tools():
    registry = MCPServerRegistry()
    registry.register(ServerConfig(name="demo", url="http://mock", transport=TransportType.SSE))
    entry = registry._entries["demo"]
    entry.state = "connected"
    entry.connection = MockDelayConnection()
    previous = entry.tools
    with patch("asyncio.wait_for", side_effect=_timeout_without_awaiting):
        assert not await registry.refresh_tools("demo")
    assert entry.tools is previous
