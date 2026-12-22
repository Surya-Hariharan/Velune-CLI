"""MCP transport layer — connect to external servers via stdio, SSE, or HTTP.

``make_connection`` builds the connection for a ``ServerConfig``; the caller
connects and disconnects it.
"""

from velune.mcp.transports.base import (
    MCPConnection,
    MCPTransportError,
    ResourceInfo,
    ServerConfig,
    ToolInfo,
    TransportType,
)
from velune.mcp.transports.factory import make_connection

__all__ = [
    "make_connection",
    "MCPConnection",
    "MCPTransportError",
    "ServerConfig",
    "TransportType",
    "ToolInfo",
    "ResourceInfo",
]
