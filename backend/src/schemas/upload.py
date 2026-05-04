"""Schemas for the upload, enrichment-trigger, and chat endpoints."""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from src.schemas.agent import EnrichmentJobResult


class ColumnMapping(BaseModel):
    """Suggested (or user-overridden) mapping from CSV/XLSX columns to
    the canonical fields the worker agents expect."""

    model_config = ConfigDict(from_attributes=True)

    company_name: Optional[str] = None
    domain: Optional[str] = None
    contact_name: Optional[str] = None
    email: Optional[str] = None


class UploadResponse(BaseModel):
    """Returned by `POST /api/v1/uploads` after a successful parse."""

    model_config = ConfigDict(from_attributes=True)

    upload_id: str
    row_count: int
    columns: list[str]
    preview: list[dict[str, Any]]
    column_mapping: ColumnMapping


class StartEnrichmentRequest(BaseModel):
    """Body for `POST /api/v1/enrichment/start`."""

    model_config = ConfigDict(from_attributes=True)

    upload_id: str
    message: str
    # When provided, overrides the auto-detected mapping for this run
    # AND is saved back so subsequent /results calls reflect what was
    # actually used. Omit to keep the auto-detected mapping.
    column_mapping: Optional[ColumnMapping] = None


class StartEnrichmentResponse(BaseModel):
    """Wraps the EnrichmentJobResult so the caller gets the upload_id back
    and can later GET /enrichment/{upload_id}/results."""

    model_config = ConfigDict(from_attributes=True)

    upload_id: str
    result: EnrichmentJobResult


class ChatRequest(BaseModel):
    """Body for `POST /api/v1/chat`."""

    model_config = ConfigDict(from_attributes=True)

    message: str = Field(..., min_length=1)
    upload_id: Optional[str] = None


class ChatResponse(BaseModel):
    """Returned by `POST /api/v1/chat`. When `upload_id` was omitted in
    the request, `result.leads` is empty and the Manager's plan summary
    or clarification is what carries information back to the user."""

    model_config = ConfigDict(from_attributes=True)

    upload_id: Optional[str] = None
    result: EnrichmentJobResult


__all__ = [
    "ChatRequest",
    "ChatResponse",
    "ColumnMapping",
    "StartEnrichmentRequest",
    "StartEnrichmentResponse",
    "UploadResponse",
]
