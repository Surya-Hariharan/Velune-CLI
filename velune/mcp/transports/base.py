"""Common types and abstract base for all MCP transports."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from velune._compat import StrEnum

logger = logging.getLogger("velune.mcp.transports")


class TransportType(StrEnum):
    """Wire protocol for an MCP server connection."""

    STDIO = "stdio"
    SSE = "sse"
    HTTP = "http"
    WEBSOCKET = "ws"


@dataclass
class ServerConfig:
    """Unified config for any MCP server regardless of transport.

    Maps directly to the shape of entries in ``.mcp.json``.
    """

    name: str
    transport: TransportType = TransportType.SSE

    # stdio fields
    command: str = ""
    args: list[str] = field(default_factory=list)

    # SSE / HTTP / WebSocket fields
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    # Common
    env: dict[str, str] = field(default_factory=dict)
    timeout: int = 30
    # True for a server a plugin registered: a stdio process gets the minimal environment from
    # velune.core.child_env (plus ``env``), not Velune's whole one. Servers from the user's
    # own config keep the full environment. Never read from a config file.
    scrub_env: bool = False
    temporary_cwd: bool = False

    @classmethod
    def from_dict(cls, name: str, d: dict[str, Any]) -> ServerConfig:
        """Build from a raw ``.mcp.json`` entry dict."""
        raw_type = str(d.get("type", "")).lower()
        if raw_type in ("sse", "http", "ws", "websocket"):
            transport = TransportType(raw_type if raw_type != "websocket" else "ws")
        elif "command" in d:
            transport = TransportType.STDIO
        else:
            transport = TransportType.SSE

        return cls(
            name=name,
            transport=transport,
            command=d.get("command", ""),
            args=list(d.get("args", [])),
            url=d.get("url", ""),
            headers=dict(d.get("headers", {})),
            env=dict(d.get("env", {})),
            timeout=int(d.get("timeout", 30)),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize back to the ``.mcp.json`` entry shape."""
        d: dict[str, Any] = {}
        if self.transport == TransportType.STDIO:
            d["command"] = self.command
            if self.args:
                d["args"] = self.args
        else:
            d["type"] = str(self.transport)
            d["url"] = self.url
            if self.headers:
                d["headers"] = self.headers
        if self.env:
            d["env"] = self.env
        if self.timeout != 30:
            d["timeout"] = self.timeout
        return d


def tool_annotations(tool: Any) -> dict[str, Any]:
    """Extract MCP tool annotations from an SDK ``Tool`` object or a raw dict.

    Returns a plain dict of boolean hints only. Anything malformed yields
    ``{}`` — which Velune treats as the most cautious case, never the least.
    """
    raw = tool.get("annotations") if isinstance(tool, dict) else getattr(tool, "annotations", None)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        dump = getattr(raw, "model_dump", None)
        try:
            raw = dump(exclude_none=True) if callable(dump) else dict(vars(raw))
        except Exception:
            return {}
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, bool)}


@dataclass
class ToolInfo:
    """Metadata about a tool exposed by an MCP server."""

    name: str
    description: str
    input_schema: dict[str, Any]
    server_name: str = ""
    #: The server's MCP tool annotations (``readOnlyHint``, ``destructiveHint``,
    #: …). Server-asserted, so Velune only ever lets them *raise* risk.
    annotations: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResourceInfo:
    """Metadata about a resource (file/data) exposed by an MCP server."""

    uri: str
    name: str
    description: str = ""
    mime_type: str = ""
    server_name: str = ""


class MCPTransportError(RuntimeError):
    """Raised when an MCP transport fails to connect or execute."""


class MCPConnection(ABC):
    """Abstract live connection to an MCP server.

    Implementations wrap the MCP Python SDK's session object for a specific
    transport type.  All methods are async; callers must ``await`` them.
    """

    def __init__(self, config: ServerConfig) -> None:
        self.config = config

    @abstractmethod
    async def connect(self) -> None:
        """Establish the connection and initialise the MCP session."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Tear down the connection and free resources."""

    @abstractmethod
    async def list_tools(self) -> list[ToolInfo]:
        """Return all tools offered by the server."""

    @abstractmethod
    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        """Call a tool and return its text output."""

    async def list_resources(self) -> list[ResourceInfo]:
        """Return all resources offered by the server (optional capability)."""
        return []

    async def read_resource(self, uri: str) -> str:
        """Read the content of a resource by URI (optional capability)."""
        raise NotImplementedError(f"{type(self).__name__} does not support resources")

    @property
    def server_name(self) -> str:
        return self.config.name

    @asynccontextmanager
    async def session(self) -> AsyncIterator[MCPConnection]:
        """Context manager: connect on enter, disconnect on exit."""
        await self.connect()
        try:
            yield self
        finally:
            await self.disconnect()


def extract_text(result: Any) -> str:
    """Pull text from an MCP CallToolResult."""
    if getattr(result, "isError", False) is True:
        raise ValueError("The MCP server rejected this tool call. Check its arguments and access.")
    parts = []
    for content in getattr(result, "content", []):
        if hasattr(content, "text"):
            parts.append(content.text)
        elif isinstance(content, dict) and "text" in content:
            parts.append(content["text"])
        else:
            parts.append(str(content))
    return "\n".join(parts) if parts else str(result)


class SessionConnection(MCPConnection):
    """A connection whose requests all go through one MCP SDK session."""

    def __init__(self, config: ServerConfig) -> None:
        super().__init__(config)
        self._session: Any = None

    async def list_tools(self) -> list[ToolInfo]:
        """List tools offered by the server."""
        if self._session is None:
            raise MCPTransportError(f"Not connected to '{self.config.name}'.")
        try:
            result = await self._session.list_tools()
        except Exception as exc:
            raise MCPTransportError(f"list_tools failed for '{self.config.name}': {exc}") from exc
        return [
            ToolInfo(
                name=t.name,
                description=t.description or "",
                input_schema=t.inputSchema or {},
                server_name=self.config.name,
                annotations=tool_annotations(t),
            )
            for t in result.tools
        ]

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        """Call a tool and return concatenated text content."""
        if self._session is None:
            raise MCPTransportError(f"Not connected to '{self.config.name}'.")
        try:
            result = await self._session.call_tool(tool_name, arguments=arguments)
        except Exception as exc:
            raise MCPTransportError(
                f"call_tool '{tool_name}' failed on '{self.config.name}': {exc}"
            ) from exc
        return extract_text(result)

    async def list_resources(self) -> list[ResourceInfo]:
        """List resources offered by the server (if supported)."""
        if self._session is None:
            return []
        try:
            result = await self._session.list_resources()
            return [
                ResourceInfo(
                    uri=str(r.uri),
                    name=r.name,
                    description=getattr(r, "description", "") or "",
                    mime_type=getattr(r, "mimeType", "") or "",
                    server_name=self.config.name,
                )
                for r in result.resources
            ]
        except Exception as exc:
            logger.debug("list_resources not supported by '%s': %s", self.config.name, exc)
            return []

    async def read_resource(self, uri: str) -> str:
        """Read a resource by URI."""
        if self._session is None:
            raise MCPTransportError(f"Not connected to '{self.config.name}'.")
        try:
            result = await self._session.read_resource(uri)
            parts = []
            for content in getattr(result, "contents", []):
                if hasattr(content, "text"):
                    parts.append(content.text)
            return "\n".join(parts)
        except Exception as exc:
            raise MCPTransportError(
                f"read_resource '{uri}' failed on '{self.config.name}': {exc}"
            ) from exc
