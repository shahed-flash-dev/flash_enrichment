"""Integration tests for `POST /api/v1/uploads`.

Drives the real ASGI stack through `httpx.AsyncClient` (the `test_client`
fixture) — file parsing, validation, and storage all run for real.
"""
from __future__ import annotations

import io

import httpx
import pytest
from openpyxl import Workbook

from src.services.upload_service import UploadService


@pytest.fixture(autouse=True)
def _clear_store() -> None:
    UploadService.clear_store()


def _xlsx_bytes(rows: list[list[str]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


# ── Tests ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_upload_csv_returns_preview_and_mapping(
    test_client: httpx.AsyncClient,
) -> None:
    csv_bytes = (
        b"Company Name,Website,Contact\n"
        b"Acme,acme.io,Priya Sharma\n"
        b"Beta,beta.example,Bob Chen\n"
    )

    response = await test_client.post(
        "/api/v1/uploads",
        files={"file": ("leads.csv", csv_bytes, "text/csv")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["row_count"] == 2
    assert body["columns"] == ["Company Name", "Website", "Contact"]
    assert len(body["preview"]) == 2
    assert body["preview"][0]["Company Name"] == "Acme"
    assert body["column_mapping"]["company_name"] == "Company Name"
    assert body["column_mapping"]["domain"] == "Website"
    assert body["column_mapping"]["contact_name"] == "Contact"
    # upload_id is a uuid hex string.
    assert isinstance(body["upload_id"], str) and len(body["upload_id"]) == 32


@pytest.mark.asyncio
async def test_upload_xlsx_round_trips_through_openpyxl(
    test_client: httpx.AsyncClient,
) -> None:
    content = _xlsx_bytes(
        [["Company", "Domain"], ["Acme", "acme.io"], ["Beta", "beta.example"]]
    )

    response = await test_client.post(
        "/api/v1/uploads",
        files={
            "file": (
                "leads.xlsx",
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["row_count"] == 2
    assert body["columns"] == ["Company", "Domain"]
    assert body["preview"][1]["Domain"] == "beta.example"


@pytest.mark.asyncio
async def test_upload_auto_detects_company_and_website_columns(
    test_client: httpx.AsyncClient,
) -> None:
    """`Company Name` → company_name, `Website` → domain (no contact column here)."""
    csv_bytes = b"Company Name,Website\nAcme,acme.io\n"

    response = await test_client.post(
        "/api/v1/uploads",
        files={"file": ("leads.csv", csv_bytes, "text/csv")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["column_mapping"]["company_name"] == "Company Name"
    assert body["column_mapping"]["domain"] == "Website"
    assert body["column_mapping"]["contact_name"] is None
    assert body["column_mapping"]["email"] is None


@pytest.mark.asyncio
async def test_upload_rejects_non_csv_or_xlsx_extension(
    test_client: httpx.AsyncClient,
) -> None:
    response = await test_client.post(
        "/api/v1/uploads",
        files={"file": ("leads.txt", b"Acme acme.io", "text/plain")},
    )

    assert response.status_code == 400
    assert "unsupported" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_upload_rejects_oversized_file(
    test_client: httpx.AsyncClient,
) -> None:
    """Just over the 10 MB ceiling — assert the production limit is honoured."""
    oversized = b"a,b\n" + (b"x" * (10 * 1024 * 1024 + 100))

    response = await test_client.post(
        "/api/v1/uploads",
        files={"file": ("leads.csv", oversized, "text/csv")},
    )

    assert response.status_code == 400
    assert "too large" in response.json()["detail"].lower()
