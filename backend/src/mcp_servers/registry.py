"""MCP server registry.

A single registry instance holds every available MCP tool. Agents look
up tools by name and dispatch via `await registry.call(name, params)`.

Tools auto-register on import of `src.mcp_servers` (see that package's
`__init__.py`). Tests typically build a fresh `MCPServerRegistry()` for
isolation rather than mutating the module-level singleton.
"""
from __future__ import annotations

import structlog

from src.mcp_servers.base_mcp_server import BaseMCPServer
from src.schemas.common import MCPToolResponse

logger = structlog.get_logger(__name__)


class MCPServerRegistry:
    """In-memory registry of MCP tool servers, keyed by tool name."""

    def __init__(self) -> None:
        self._servers: dict[str, BaseMCPServer] = {}

    def register(self, server: BaseMCPServer) -> None:
        """Register a server under its declared `name`.

        Raises `ValueError` if a server with the same name is already
        registered. Failing loud is intentional — silent shadowing of
        tools would be a debugging nightmare.
        """
        if server.name in self._servers:
            raise ValueError(
                f"MCP server '{server.name}' is already registered "
                f"(existing: {type(self._servers[server.name]).__name__}, "
                f"new: {type(server).__name__})"
            )
        self._servers[server.name] = server
        logger.info("mcp_server_registered", tool=server.name)

    def get(self, name: str) -> BaseMCPServer:
        """Return the server registered under `name`. Raises `KeyError`."""
        return self._servers[name]

    def list_tools(self) -> list[dict]:
        """Return tool definitions for every registered server."""
        return [server.get_tool_definition() for server in self._servers.values()]

    async def call(self, tool_name: str, params: dict) -> MCPToolResponse:
        """Dispatch a tool call by name. Never raises.

        Unknown tool names produce a structured error response so agents
        in a tool-calling loop don't have to wrap calls in try/except.
        """
        server = self._servers.get(tool_name)
        if server is None:
            logger.warning("mcp_unknown_tool", tool=tool_name)
            return MCPToolResponse(
                status="error",
                error_message=f"unknown tool: {tool_name!r}",
                cached=False,
                duration_ms=0,
            )
        return await server.execute(params)


# Module-level singleton. Importers go through this; tests that need
# isolation should create a fresh `MCPServerRegistry()` instead.
registry = MCPServerRegistry()
