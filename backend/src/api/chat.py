"""Chat endpoint.

A single-shot REST endpoint for now — WebSocket streaming lands in
Sprint 5 Task 3. Both with-upload and without-upload paths flow through
the same `EnrichmentService.enrich(...)` call so there's one place to
maintain. Without an upload, `leads=[]` and the service still consults
the Manager (returning a plan summary or a clarification).
"""
from __future__ import annotations

import structlog
from fastapi import APIRouter, HTTPException, status

from src.schemas.agent import EnrichmentRequest
from src.schemas.upload import ChatRequest, ChatResponse
from src.services.enrichment_service import EnrichmentService
from src.services.upload_service import UploadService

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("", response_model=ChatResponse)
async def chat(body: ChatRequest) -> ChatResponse:
    service = UploadService()
    leads: list[dict] = []
    upload_id: str | None = None

    if body.upload_id is not None:
        upload = service.get(body.upload_id)
        if upload is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"upload not found: {body.upload_id}",
            )
        upload_id = body.upload_id
        # Same lead-building logic as /enrichment/start. Imported here
        # to avoid an api → api dependency at module-load time.
        from src.api.enrichment import _rows_to_leads

        leads = _rows_to_leads(upload.rows, upload.column_mapping)

    request = EnrichmentRequest(message=body.message)
    result = await EnrichmentService().enrich(request, leads)

    if upload_id is not None:
        service.attach_results(upload_id, result)

    logger.info(
        "chat_handled",
        upload_id=upload_id,
        lead_count=len(leads),
        status=result.status,
    )

    return ChatResponse(upload_id=upload_id, result=result)


__all__ = ["router"]
