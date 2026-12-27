"""stdio transport — launch a local MCP server as a subprocess.

This is the most common transport for community MCP servers (e.g.
``@modelcontextprotocol/server-filesystem``, ``mcp-server-sqlite``).
The subprocess receives JSON-RPC messages on its stdin and writes responses
to its stdout; stderr is captured as debug logging.

Example config (in ``.mcp.json``)::

    {
      "filesystem": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
        "env": {"LOG_LEVEL": "debug"}
      }
    }
"""

from __future__ import annotations

import logging
import os
import tempfile

from velune.core.terminal_guard import screen_owned, subprocess_errlog
from velune.mcp.transports.base import (
    MCPTransportError,
    ServerConfig,
    SessionConnection,
)

logger = logging.getLogger("velune.mcp.transports.stdio")


class StdioConnection(SessionConnection):
    """Live connection to a stdio-based MCP server subprocess."""

    def __init__(self, config: ServerConfig) -> None:
        super().__init__(config)
        self._transport_ctx = None
        self._session_ctx = None
        self._session = None
        self._work = None

    async def connect(self) -> None:
        """Spawn the subprocess and initialise the MCP session."""
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        if not self.config.command:
            raise MCPTransportError(
                f"stdio server '{self.config.name}' has no 'command' configured."
            )

        if self.config.scrub_env:
            # A plugin's server: only the minimal environment plus what the plugin declared.
            from velune.core.child_env import plugin_child_env

            proc_env = plugin_child_env(self.config.env)
        else:
            proc_env = {**os.environ}
            proc_env.update(self.config.env)

        if self.config.temporary_cwd:
            self._work = tempfile.TemporaryDirectory(
                prefix="velune-browser-", ignore_cleanup_errors=True
            )
        params = StdioServerParameters(
            command=self.config.command,
            args=self.config.args,
            env=proc_env,
            cwd=self._work.name if self._work else None,
        )

        logger.debug("stdio connect: %s", self.config.name)

        # A server's stderr goes straight to the terminal unless it is redirected, which
        # would draw over the full-screen UI.
        errlog = subprocess_errlog() if screen_owned() else None
        try:
            self._transport_ctx = (
                stdio_client(params) if errlog is None else stdio_client(params, errlog=errlog)
            )
            read, write = await self._transport_ctx.__aenter__()
        except FileNotFoundError:
            raise MCPTransportError(
                f"stdio command not found: '{self.config.command}'. Is the server installed?"
            )
        except Exception as exc:
            raise MCPTransportError(
                f"stdio server '{self.config.name}' failed to start: {exc}"
            ) from exc
        finally:
            if errlog is not None:
                errlog.close()  # the child holds its own handle

        try:
            self._session_ctx = ClientSession(read, write)
            self._session = await self._session_ctx.__aenter__()
            await self._session.initialize()
        except Exception as exc:
            # Clean up the transport if session init fails
            try:
                await self._transport_ctx.__aexit__(None, None, None)
            except Exception:
                pass
            raise MCPTransportError(
                f"MCP session init failed for '{self.config.name}': {exc}"
            ) from exc

        logger.info("stdio MCP server '%s' connected.", self.config.name)

    async def disconnect(self) -> None:
        """Terminate the subprocess and clean up."""
        for ctx in (self._session_ctx, self._transport_ctx):
            if ctx is not None:
                try:
                    await ctx.__aexit__(None, None, None)
                except Exception as exc:
                    logger.debug("Disconnect error for '%s': %s", self.config.name, exc)
        self._session = None
        self._session_ctx = None
        self._transport_ctx = None
        if self._work:
            self._work.cleanup()
            self._work = None
        logger.debug("stdio MCP server '%s' disconnected.", self.config.name)
