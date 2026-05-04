"""Enrichment trigger + result-fetch endpoints.

`POST /api/v1/enrichment/start` runs the EnrichmentService synchronously
within the request handler. For MVP demos with 5–50 leads this is fine
(30s–few minutes); Celery-backed background execution lands in Sprint 7.

If the request body carries a `column_mapping`, it overrides the
auto-detected mapping AND is saved back so a subsequent `/results`
lookup reflects what was actually used to build the lead dicts.
"""
from __future__ import annotations

from typing import Any

import structlog
from fastapi import APIRouter, HTTPException, status

from src.schemas.agent import EnrichmentRequest
from src.schemas.upload import (
    ColumnMapping,
    StartEnrichmentRequest,
    StartEnrichmentResponse,
)
from src.services.enrichment_service import EnrichmentService
from src.services.upload_service import UploadData, UploadService

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/enrichment", tags=["enrichment"])


@router.post("/start", response_model=StartEnrichmentResponse)
async def start_enrichment(
    body: StartEnrichmentRequest,
) -> StartEnrichmentResponse:
    service = UploadService()
    upload = service.get(body.upload_id)
    if upload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"upload not found: {body.upload_id}",
        )

    # User-supplied mapping wins over auto-detection.
    mapping = body.column_mapping or upload.column_mapping

    leads = _rows_to_leads(upload.rows, mapping)
    request = EnrichmentRequest(message=body.message)
    result = await EnrichmentService().enrich(request, leads)

    # Persist the result (and any overridden mapping) so the user can
    # come back via /results and see consistent data.
    service.attach_results(
        body.upload_id,
        result,
        column_mapping=body.column_mapping,
    )

    logger.info(
        "enrichment_finished",
        upload_id=body.upload_id,
        status=result.status,
        successful=result.successful,
        failed=result.failed,
    )

    return StartEnrichmentResponse(upload_id=body.upload_id, result=result)


@router.get(
    "/{upload_id}/results", response_model=StartEnrichmentResponse
)
async def get_results(upload_id: str) -> StartEnrichmentResponse:
    service = UploadService()
    upload = service.get(upload_id)
    if upload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"upload not found: {upload_id}",
        )
    if upload.results is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no results yet for upload {upload_id}",
        )

    return StartEnrichmentResponse(
        upload_id=upload_id, result=upload.results
    )


def _rows_to_leads(
    rows: list[dict[str, Any]], mapping: ColumnMapping
) -> list[dict[str, Any]]:
    """Build the lead dicts the EnrichmentService expects.

    Each lead carries BOTH the normalised fields (so workers can pick
    them up by name) AND the raw source columns (so the Manager has
    full context if it wants to reference unmapped columns).
    """
    leads: list[dict[str, Any]] = []
    for row in rows:
        lead: dict[str, Any] = dict(row)  # original cells
        if mapping.company_name and mapping.company_name in row:
            lead["company_name"] = row[mapping.company_name]
        if mapping.domain and mapping.domain in row:
            lead["company_domain"] = row[mapping.domain]
            lead["domain"] = row[mapping.domain]
        if mapping.contact_name and mapping.contact_name in row:
            lead["contact_name"] = row[mapping.contact_name]
        if mapping.email and mapping.email in row:
            lead["email"] = row[mapping.email]
        leads.append(lead)
    return leads


__all__ = ["router"]
