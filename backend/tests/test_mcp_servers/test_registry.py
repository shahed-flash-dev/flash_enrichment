"""Tests for MCPServerRegistry.

Each test builds a fresh `MCPServerRegistry()` so the module-level
singleton (and any auto-registered tools) doesn't leak in.
"""
from __future__ import annotations

import pytest
from pydantic import BaseModel

from src.mcp_servers.base_mcp_server import BaseMCPServer
from src.mcp_servers.registry import MCPServerRegistry


# ── Test doubles ──────────────────────────────────────────────────────────


class _In(BaseModel):
    x: int


class _Out(BaseModel):
    y: int


class FakeServer(BaseMCPServer):
    name = "fake"
    description = "Fake test server."
    input_schema = _In
    output_schema = _Out

    async def _execute(self, params: _In) -> _Out:  # type: ignore[override]
        return _Out(y=params.x + 1)


class OtherServer(BaseMCPServer):
    name = "other"
    description = "A second fake test server."
    input_schema = _In
    output_schema = _Out

    async def _execute(self, params: _In) -> _Out:  # type: ignore[override]
        return _Out(y=params.x * 10)


# ── Tests ─────────────────────────────────────────────────────────────────


def test_register_then_get_returns_same_instance() -> None:
    registry = MCPServerRegistry()
    server = FakeServer()

    registry.register(server)

    assert registry.get("fake") is server


def test_get_unknown_name_raises_keyerror() -> None:
    registry = MCPServerRegistry()

    with pytest.raises(KeyError):
        registry.get("does_not_exist")


def test_register_duplicate_name_raises_valueerror() -> None:
    """Silent overwrite is a bug factory — registry rejects duplicates."""
    registry = MCPServerRegistry()
    registry.register(FakeServer())

    with pytest.raises(ValueError) as exc_info:
        registry.register(FakeServer())

    assert "fake" in str(exc_info.value)


def test_list_tools_returns_one_definition_per_server() -> None:
    registry = MCPServerRegistry()
    registry.register(FakeServer())
    registry.register(OtherServer())

    definitions = registry.list_tools()

    assert len(definitions) == 2
    names = {d["name"] for d in definitions}
    assert names == {"fake", "other"}


@pytest.mark.asyncio
async def test_call_with_valid_tool_returns_success_response() -> None:
    registry = MCPServerRegistry()
    registry.register(FakeServer())

    response = await registry.call("fake", {"x": 7})

    assert response.status == "success"
    assert response.data == {"y": 8}


@pytest.mark.asyncio
async def test_call_with_unknown_tool_returns_error_response() -> None:
    """Unknown-tool dispatch is a structured error, not an exception."""
    registry = MCPServerRegistry()

    response = await registry.call("nope", {})

    assert response.status == "error"
    assert "unknown tool" in (response.error_message or "")
    assert "nope" in (response.error_message or "")
