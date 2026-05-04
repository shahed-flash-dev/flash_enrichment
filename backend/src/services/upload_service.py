"""Upload parsing + in-memory store.

Two responsibilities:

1. Parse CSV / XLSX bytes into a list of dict rows + the column header
   list. CSV path is BOM-aware (UTF-8 BOM, falls back to UTF-8 then
   latin-1) and uses `csv.Sniffer` to pick between `,`, `;`, `\\t`.
2. Hold parsed uploads in a process-local dict keyed by upload_id, plus
   the (possibly later-attached) `EnrichmentJobResult`. Lost on restart;
   persistent storage is a Sprint-7 task.

Auto-detection: most-specific field first (email → domain → company_name →
contact_name) so common-but-ambiguous columns like "name" can't steal a
slot that "company name" should own.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any, Optional

from openpyxl import load_workbook
from pydantic import BaseModel, ConfigDict, Field

from src.schemas.agent import EnrichmentJobResult
from src.schemas.upload import ColumnMapping


# ── In-memory store ────────────────────────────────────────────────────


class UploadData(BaseModel):
    """One uploaded file plus (optionally) its enrichment results."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    upload_id: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    column_mapping: ColumnMapping
    created_at: datetime
    results: Optional[EnrichmentJobResult] = None


# Module-level. Process-local. Cleared between tests via fixture.
_uploads: dict[str, UploadData] = {}


# ── Field-detection patterns ───────────────────────────────────────────

# Order = priority. Most specific field first so generic patterns like
# "name" don't steal a column that a more specific field should claim.
_FIELD_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("email", ("email", "e mail", "email address")),
    ("domain", ("domain", "website", "url", "site", "web")),
    ("company_name", ("company name", "company", "org", "organization")),
    ("contact_name", ("contact name", "contact", "person", "name")),
)


def _normalise(text: str) -> str:
    """Lowercase + strip + collapse `_` and `-` into single spaces."""
    return (
        text.strip()
        .lower()
        .replace("_", " ")
        .replace("-", " ")
    )


# ── Service ────────────────────────────────────────────────────────────


class UploadService:
    """Stateless facade over the parsing helpers + the module store."""

    # Surfaced as instance methods for symmetry with the rest of the
    # service layer; each one is internally pure.

    def parse_csv(
        self, file_content: bytes
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Decode + parse CSV bytes. Returns `(rows, columns)`.

        Raises `ValueError` on undecodable input or missing header row.
        """
        text = _decode_bytes(file_content)
        # Pick a delimiter from the first ~1KB; default to comma on failure.
        sample = text[:1024]
        delimiter = ","
        try:
            sniffed = csv.Sniffer().sniff(sample, delimiters=",;\t")
            delimiter = sniffed.delimiter
        except csv.Error:
            pass

        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise ValueError("CSV is empty (no header row)") from exc

        columns = [c.strip() for c in header]
        rows: list[dict[str, Any]] = []
        for raw in reader:
            # Skip rows that are entirely empty / whitespace.
            if not any((cell or "").strip() for cell in raw):
                continue
            # Pad short rows with "" so the dict has the full key set.
            padded = list(raw) + [""] * (len(columns) - len(raw))
            rows.append({col: padded[i] for i, col in enumerate(columns)})
        return rows, columns

    def parse_xlsx(
        self, file_content: bytes
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Parse the first sheet of an XLSX. Returns `(rows, columns)`."""
        workbook = load_workbook(
            io.BytesIO(file_content), read_only=True, data_only=True
        )
        try:
            sheet = workbook[workbook.sheetnames[0]]
            iterator = sheet.iter_rows(values_only=True)
            try:
                header_row = next(iterator)
            except StopIteration as exc:
                raise ValueError("XLSX has no header row") from exc

            columns = [
                str(c).strip() if c is not None else "" for c in header_row
            ]
            rows: list[dict[str, Any]] = []
            for raw in iterator:
                if all(cell is None for cell in raw):
                    continue
                padded = list(raw) + [None] * (len(columns) - len(raw))
                rows.append(
                    {
                        col: ("" if padded[i] is None else padded[i])
                        for i, col in enumerate(columns)
                    }
                )
            return rows, columns
        finally:
            workbook.close()

    def auto_detect_columns(self, columns: list[str]) -> ColumnMapping:
        """Map column headers to our four canonical fields.

        Each column is claimed by at most one field. Iteration order is
        most-specific-field first so general patterns can't preempt
        specific ones.
        """
        normalised = {col: _normalise(col) for col in columns}
        used: set[str] = set()
        mapping: dict[str, Optional[str]] = {
            "email": None,
            "domain": None,
            "company_name": None,
            "contact_name": None,
        }

        for field, patterns in _FIELD_PATTERNS:
            for col in columns:
                if col in used:
                    continue
                col_norm = normalised[col]
                if any(_pattern_matches(p, col_norm) for p in patterns):
                    mapping[field] = col
                    used.add(col)
                    break

        return ColumnMapping(**mapping)

    # ── Store helpers ──────────────────────────────────────────────────

    def store(self, data: UploadData) -> None:
        _uploads[data.upload_id] = data

    def get(self, upload_id: str) -> Optional[UploadData]:
        return _uploads.get(upload_id)

    def attach_results(
        self,
        upload_id: str,
        results: EnrichmentJobResult,
        *,
        column_mapping: Optional[ColumnMapping] = None,
    ) -> None:
        """Record `results` against the upload. Optionally update the
        stored mapping (if the user overrode it on /start)."""
        data = _uploads.get(upload_id)
        if data is None:
            return
        data.results = results
        if column_mapping is not None:
            data.column_mapping = column_mapping

    @staticmethod
    def clear_store() -> None:
        """Test-only: empty the in-memory store between runs."""
        _uploads.clear()


def _pattern_matches(pattern: str, col_norm: str) -> bool:
    """True if `pattern` matches `col_norm` exactly OR via containment
    in either direction. Both inputs are pre-normalised."""
    p = _normalise(pattern)
    if p == col_norm:
        return True
    if p in col_norm:
        return True
    if col_norm in p:
        return True
    return False


def _decode_bytes(content: bytes) -> str:
    """BOM-aware decode. Tries utf-8-sig → utf-8 → latin-1."""
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("file content is not valid text")


def now_utc() -> datetime:
    """Tz-aware timestamp factory; wrapped so tests can monkeypatch it."""
    return datetime.now(timezone.utc)


__all__ = ["UploadData", "UploadService", "now_utc"]
