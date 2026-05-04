"""Integration tests for the enrichment endpoints.

The EnrichmentService is mocked at the import location used by the
route — these tests verify the route wiring (404s, mapping override,
storing results), not the service's internals (covered by
`test_enrichment_service.py`).
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from src.schemas.agent import EnrichmentJobResult, LeadEnrichmentResult
from src.schemas.upload import ColumnMapping
from src.services.upload_service import UploadData, UploadService


@pytest.fixture(autouse=True)
def _clear_store() -> None:
    UploadService.clear_store()


def _store_upload(
    upload_id: str = "u_abc", *, mapping: ColumnMapping | None = None
) -> UploadData:
    upload = UploadData(
        upload_id=upload_id,
        rows=[
            {"Company Name": "Acme", "Website": "acme.io"},
            {"Company Name": "Beta", "Website": "beta.example"},
        ],
        columns=["Company Name", "Website"],
        column_mapping=mapping
        or ColumnMapping(company_name="Company Name", domain="Website"),
        created_at=datetime.now(timezone.utc),
    )
    UploadService().store(upload)
    return upload


def _stub_job_result(
    *, status: str = "completed", successful: int = 2
) -> EnrichmentJobResult:
    return EnrichmentJobResult(
        status=status,  # type: ignore[arg-type]
        plan_summary="stub plan",
        clarification=None,
        leads=[],
        total_leads=2,
        successful=successful,
        failed=2 - successful,
    )


# ── Tests ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_start_enrichment_with_valid_upload_id_returns_results(
    test_client: httpx.AsyncClient, mocker
) -> None:
    _store_upload("u_ok")
    enrich_mock = AsyncMock(return_value=_stub_job_result())
    mocker.patch(
        "src.api.enrichment.EnrichmentService",
        return_value=type("S", (), {"enrich": enrich_mock})(),
    )

    response = await test_client.post(
        "/api/v1/enrichment/start",
        json={"upload_id": "u_ok", "message": "find CTOs and emails"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["upload_id"] == "u_ok"
    assert body["result"]["status"] == "completed"
    assert body["result"]["successful"] == 2
    enrich_mock.assert_awaited_once()
    # Verify the leads were built from the stored rows + mapping.
    call_args = enrich_mock.await_args
    leads = call_args.args[1]
    assert len(leads) == 2
    assert leads[0]["company_name"] == "Acme"
    assert leads[0]["company_domain"] == "acme.io"
    # Original cells preserved alongside the normalised fields.
    assert leads[0]["Company Name"] == "Acme"


@pytest.mark.asyncio
async def test_start_enrichment_with_unknown_upload_id_returns_404(
    test_client: httpx.AsyncClient,
) -> None:
    response = await test_client.post(
        "/api/v1/enrichment/start",
        json={"upload_id": "nope", "message": "find anything"},
    )

    assert response.status_code == 404
    assert "upload not found" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_get_results_after_start_returns_stored_result(
    test_client: httpx.AsyncClient, mocker
) -> None:
    _store_upload("u_done")
    job = _stub_job_result(status="partial", successful=1)
    enrich_mock = AsyncMock(return_value=job)
    mocker.patch(
        "src.api.enrichment.EnrichmentService",
        return_value=type("S", (), {"enrich": enrich_mock})(),
    )

    # Trigger so the result gets attached to the upload.
    await test_client.post(
        "/api/v1/enrichment/start",
        json={"upload_id": "u_done", "message": "x"},
    )

    response = await test_client.get("/api/v1/enrichment/u_done/results")

    assert response.status_code == 200
    body = response.json()
    assert body["upload_id"] == "u_done"
    assert body["result"]["status"] == "partial"
    assert body["result"]["successful"] == 1


@pytest.mark.asyncio
async def test_get_results_for_unknown_upload_returns_404(
    test_client: httpx.AsyncClient,
) -> None:
    response = await test_client.get("/api/v1/enrichment/missing/results")

    assert response.status_code == 404
