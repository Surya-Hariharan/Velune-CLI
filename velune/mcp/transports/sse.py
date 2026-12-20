"""SSE (Server-Sent Events) transport for hosted MCP servers.

This wraps the existing mcp SDK sse_client, adding SSRF protection from
:mod:`velune.mcp.security` and resource support.

Example config (in ``.mcp.json``)::

    {
      "github": {
        "type": "sse",
        "url": "https://mcp.github.com/sse"
      }
    }
"""

from __future__ import annotations

import logging
from typing import Any

from velune.mcp.transports.base import (
    MCPTransportError,
    ServerConfig,
    SessionConnection,
)

logger = logging.getLogger("velune.mcp.transports.sse")


class SSEConnection(SessionConnection):
    """Live connection to an SSE-based MCP server."""

    def __init__(
        self,
        config: ServerConfig,
        allowed_hosts: list[str] | None = None,
    ) -> None:
        super().__init__(config)
        self._allowed_hosts = allowed_hosts
        self._sse_ctx = None
        self._session_ctx = None
        self._session = None

    async def connect(self) -> None:
        from mcp import ClientSession
        from mcp.client.sse import sse_client

        from velune.mcp.security import validate_mcp_url

        url = self.config.url
        if not url:
            raise MCPTransportError(f"SSE server '{self.config.name}' has no 'url' configured.")

        validate_mcp_url(url, self._allowed_hosts)

        # Inject custom headers into the SSE connection if needed
        kwargs: dict[str, Any] = {"url": url}
        if self.config.headers:
            kwargs["headers"] = self.config.headers

        logger.debug("SSE connect: %s", url)
        try:
            self._sse_ctx = sse_client(**kwargs)
            read, write = await self._sse_ctx.__aenter__()
        except Exception as exc:
            raise MCPTransportError(
                f"SSE connection failed for '{self.config.name}' ({url}): {exc}"
            ) from exc

        try:
            self._session_ctx = ClientSession(read, write)
            self._session = await self._session_ctx.__aenter__()
            await self._session.initialize()
        except Exception as exc:
            try:
                await self._sse_ctx.__aexit__(None, None, None)
            except Exception:
                pass
            raise MCPTransportError(
                f"MCP session init failed for '{self.config.name}': {exc}"
            ) from exc

        logger.info("SSE MCP server '%s' connected at %s.", self.config.name, url)

    async def disconnect(self) -> None:
        for ctx in (self._session_ctx, self._sse_ctx):
            if ctx is not None:
                try:
                    await ctx.__aexit__(None, None, None)
                except Exception as exc:
                    logger.debug("Disconnect error for '%s': %s", self.config.name, exc)
        self._session = None
        self._session_ctx = None
        self._sse_ctx = None
