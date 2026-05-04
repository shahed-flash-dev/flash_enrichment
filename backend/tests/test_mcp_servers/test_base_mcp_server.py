"""Tests for the BaseMCPServer pattern.

These tests use a tiny `DummyMCPServer` so we can exercise the public
contract — validation, success wrapping, exception swallowing, timing,
and tool-definition shape — without depending on any real backend.
"""
from __future__ import annotations

import pytest
from pydantic import BaseModel

from src.mcp_servers.base_mcp_server import BaseMCPServer


# ── Test doubles ──────────────────────────────────────────────────────────


class DummyInput(BaseModel):
    value: int


class DummyOutput(BaseModel):
    doubled: int


class DummyMCPServer(BaseMCPServer):
    """Minimal subclass used to exercise the base contract."""

    name = "dummy"
    description = "Doubles a number. For tests only."
    input_schema = DummyInput
    output_schema = DummyOutput

    async def _execute(self, params: DummyInput) -> DummyOutput:  # type: ignore[override]
        return DummyOutput(doubled=params.value * 2)


class ExplodingMCPServer(BaseMCPServer):
    """Subclass whose `_execute` always raises — used to test the catch-all."""

    name = "exploding"
    description = "Always raises. For tests only."
    input_schema = DummyInput
    output_schema = DummyOutput

    async def _execute(self, params: DummyInput) -> DummyOutput:  # type: ignore[override]
        raise RuntimeError("boom")


# ── Tests ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_execute_with_dict_input_returns_success() -> None:
    """Dict input is validated against `input_schema` and wrapped on success."""
    server = DummyMCPServer()

    response = await server.execute({"value": 21})

    assert response.status == "success"
    assert response.data == {"doubled": 42}
    assert response.error_message is None
    assert response.cached is False
    assert response.duration_ms is not None
    assert response.duration_ms >= 0


@pytest.mark.asyncio
async def test_execute_with_basemodel_input_passes_through() -> None:
    """An already-validated `BaseModel` is used as-is (dict|BaseModel contract)."""
    server = DummyMCPServer()

    response = await server.execute(DummyInput(value=5))

    assert response.status == "success"
    assert response.data == {"doubled": 10}


@pytest.mark.asyncio
async def test_execute_with_invalid_input_returns_error() -> None:
    """Bad input (wrong type) yields an error response, not an exception."""
    server = DummyMCPServer()

    response = await server.execute({"value": "not-a-number"})

    assert response.status == "error"
    assert response.error_message is not None
    assert "invalid input" in response.error_message
    assert response.duration_ms is not None
    assert response.duration_ms >= 0


@pytest.mark.asyncio
async def test_execute_swallows_subclass_exceptions() -> None:
    """`_execute` raising must yield an error response, never propagate."""
    server = ExplodingMCPServer()

    response = await server.execute({"value": 1})

    assert response.status == "error"
    assert "RuntimeError" in (response.error_message or "")
    assert "boom" in (response.error_message or "")
    # Even on the error path, duration is always populated.
    assert response.duration_ms is not None
    assert response.duration_ms >= 0


@pytest.mark.asyncio
async def test_execute_always_sets_cached_false() -> None:
    """The base class always reports `cached=False`; per-tool cache flags
    live in the tool's own output schema (e.g. db_cache.hit)."""
    server = DummyMCPServer()

    success = await server.execute({"value": 1})
    failure = await server.execute({"value": "x"})

    assert success.cached is False
    assert failure.cached is False


def test_get_tool_definition_returns_expected_shape() -> None:
    """`get_tool_definition` returns name/description/JSON-schema input."""
    server = DummyMCPServer()

    definition = server.get_tool_definition()

    assert set(definition.keys()) == {"name", "description", "input_schema"}
    assert definition["name"] == "dummy"
    assert definition["description"].startswith("Doubles a number")

    schema = definition["input_schema"]
    assert isinstance(schema, dict)
    # Pydantic v2's JSON Schema includes a `properties` key with `value`.
    assert "properties" in schema
    assert "value" in schema["properties"]
