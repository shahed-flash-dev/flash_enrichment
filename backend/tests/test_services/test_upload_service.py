"""Unit tests for the upload service.

Pure-function level — no HTTP. Each parser is exercised with hand-built
bytes; auto-detection is exercised with column-name lists.
"""
from __future__ import annotations

import io

import pytest
from openpyxl import Workbook

from src.services.upload_service import UploadService


@pytest.fixture(autouse=True)
def _clear_store() -> None:
    """Empty the module store between tests so state can't leak."""
    UploadService.clear_store()


# ── parse_csv ───────────────────────────────────────────────────────────


def test_parse_csv_extracts_rows_and_columns() -> None:
    service = UploadService()
    content = b"Company Name,Website\nAcme,acme.io\nBeta,beta.example\n"

    rows, columns = service.parse_csv(content)

    assert columns == ["Company Name", "Website"]
    assert rows == [
        {"Company Name": "Acme", "Website": "acme.io"},
        {"Company Name": "Beta", "Website": "beta.example"},
    ]


def test_parse_csv_strips_utf8_bom() -> None:
    """UTF-8 BOM at the start of the file must not pollute the first column."""
    service = UploadService()
    content = b"\xef\xbb\xbfCompany,Website\nAcme,acme.io\n"

    rows, columns = service.parse_csv(content)

    assert columns == ["Company", "Website"]  # not "﻿Company"
    assert rows[0]["Company"] == "Acme"


# ── parse_xlsx ──────────────────────────────────────────────────────────


def test_parse_xlsx_extracts_rows_and_columns_from_first_sheet() -> None:
    """Build a tiny workbook in memory, save → bytes, parse round-trip."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Company Name", "Website"])
    sheet.append(["Acme", "acme.io"])
    sheet.append(["Beta", "beta.example"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()

    rows, columns = UploadService().parse_xlsx(buffer.getvalue())

    assert columns == ["Company Name", "Website"]
    assert rows == [
        {"Company Name": "Acme", "Website": "acme.io"},
        {"Company Name": "Beta", "Website": "beta.example"},
    ]


# ── auto_detect_columns ─────────────────────────────────────────────────


def test_auto_detect_columns_maps_common_header_names() -> None:
    mapping = UploadService().auto_detect_columns(
        ["Company Name", "Website", "Contact", "Email Address"]
    )

    assert mapping.company_name == "Company Name"
    assert mapping.domain == "Website"
    assert mapping.contact_name == "Contact"
    assert mapping.email == "Email Address"


def test_auto_detect_columns_returns_all_none_for_unknown_headers() -> None:
    mapping = UploadService().auto_detect_columns(["Foo", "Bar", "Baz"])

    assert mapping.company_name is None
    assert mapping.domain is None
    assert mapping.contact_name is None
    assert mapping.email is None
