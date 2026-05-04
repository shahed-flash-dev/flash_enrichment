"""Tests for `POST /api/v1/chat`.

Two paths: with `upload_id` (looks up stored leads, runs enrichment),
and without (Manager-only, `leads=[]`).
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from src.schemas.agent import EnrichmentJobResult
from src.schemas.upload import ColumnMapping
from src.services.upload_service import UploadData, UploadService


@pytest.fixture(autouse=True)
def _clear_store() -> None:
    UploadService.clear_store()


def _stub_result(
    *, status: str = "completed", clarification: str | None = None
) -> EnrichmentJobResult:
    return EnrichmentJobResult(
        status=status,  # type: ignore[arg-type]
        plan_summary="stub plan",
        clarification=clarification,
        leads=[],
        total_leads=0,
        successful=0,
        failed=0,
    )


@pytest.mark.asyncio
async def test_chat_with_upload_id_runs_enrichment_with_stored_leads(
    test_client: httpx.AsyncClient, mocker
) -> None:
    UploadService().store(
        UploadData(
            upload_id="u_chat",
            rows=[{"Company": "Acme", "Domain": "acme.io"}],
            columns=["Company", "Domain"],
            column_mapping=ColumnMapping(
                company_name="Company", domain="Domain"
            ),
            created_at=datetime.now(timezone.utc),
        )
    )
    enrich_mock = AsyncMock(return_value=_stub_result())
    mocker.patch(
        "src.api.chat.EnrichmentService",
        return_value=type("S", (), {"enrich": enrich_mock})(),
    )

    response = await test_client.post(
        "/api/v1/chat",
        json={"upload_id": "u_chat", "message": "find CTOs and emails"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["upload_id"] == "u_chat"
    assert body["result"]["status"] == "completed"

    # Service was called with the lead built from the stored row.
    leads = enrich_mock.await_args.args[1]
    assert len(leads) == 1
    assert leads[0]["company_name"] == "Acme"
    assert leads[0]["company_domain"] == "acme.io"


@pytest.mark.asyncio
async def test_chat_without_upload_id_runs_manager_only_with_empty_leads(
    test_client: httpx.AsyncClient, mocker
) -> None:
    enrich_mock = AsyncMock(
        return_value=_stub_result(clarification="Which role should I look for?")
    )
    mocker.patch(
        "src.api.chat.EnrichmentService",
        return_value=type("S", (), {"enrich": enrich_mock})(),
    )

    response = await test_client.post(
        "/api/v1/chat", json={"message": "enrich these"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["upload_id"] is None
    assert body["result"]["clarification"] == "Which role should I look for?"

    # Service called with empty leads list (Manager-only path).
    leads = enrich_mock.await_args.args[1]
    assert leads == []
