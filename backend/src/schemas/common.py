"""Shared Pydantic schemas used across multiple API and agent boundaries.

These types are the contract for any data crossing a module boundary —
HTTP request/response, MCP tool input/output, agent task/result. Keeping
them in one place avoids drift between callers and producers.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class ConfidenceScore(BaseModel):
    """A single confidence assessment attached to an enriched data point."""

    model_config = ConfigDict(from_attributes=True)

    score: Annotated[int, Field(ge=0, le=100)]
    reason: str
    source_url: Optional[str] = None
    method: str
    verified_at: Optional[datetime] = None


class MCPToolCall(BaseModel):
    """An agent's request to invoke an MCP tool."""

    model_config = ConfigDict(from_attributes=True)

    tool: str
    params: dict[str, Any]


class MCPToolResponse(BaseModel):
    """An MCP tool's reply to a single call.

    `error_message` is independent of `status` (rather than being required
    when `status == "error"`) so callers can attach a soft warning to a
    success response without re-categorising it as an error.
    """

    model_config = ConfigDict(from_attributes=True)

    status: Literal["success", "error"]
    data: Optional[dict[str, Any]] = None
    error_message: Optional[str] = None
    cached: bool = False
    duration_ms: Optional[int] = None


class PaginatedResponse(BaseModel, Generic[T]):
    """Generic envelope for paginated list endpoints."""

    model_config = ConfigDict(from_attributes=True)

    items: list[T]
    total: int
    page: int
    per_page: int
