"""Keep SDK transport contexts on the task that opened them, including cancellation."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack

from velune.mcp.transports.base import MCPConnection, MCPTransportError


class SessionOwner(MCPConnection):
    def __init__(self, connection, login=None):
        super().__init__(connection.config)
        self.connection = connection
        self.login = login
        self.stop = asyncio.Event()
        self.task = None

    async def _serve(self, ready):
        async with AsyncExitStack() as stack:
            if self.login:
                from velune.mcp.login import authorization

                self.connection.auth = await stack.enter_async_context(authorization(self.login))
            try:
                await self.connection.connect()
                ready.set()
                await self.stop.wait()
            finally:
                await self.connection.disconnect()

    async def connect(self):
        ready = asyncio.Event()
        self.task = asyncio.create_task(self._serve(ready))
        waiting = asyncio.create_task(ready.wait())
        try:
            await asyncio.wait([waiting, self.task], return_when=asyncio.FIRST_COMPLETED)
            if self.task.done():
                await self.task
                raise MCPTransportError("MCP session ended during setup.")
        except asyncio.CancelledError:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            raise
        finally:
            waiting.cancel()

    async def disconnect(self):
        self.stop.set()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)

    async def list_tools(self):
        return await self.connection.list_tools()

    async def list_resources(self):
        return await self.connection.list_resources()

    async def read_resource(self, uri):
        return await self.connection.read_resource(uri)

    async def call_tool(self, tool_name, arguments):
        if self.task is None or self.task.done():
            raise MCPTransportError("MCP session closed. Reconnect the server.")
        return await self.connection.call_tool(tool_name, arguments)
