"""File upload endpoint.

Validation order (cheapest first): extension → size → parse. Each
failure surfaces a 400 with a specific message so the frontend can
show useful feedback.

Tunables (`_MAX_UPLOAD_BYTES`, `_ALLOWED_EXTENSIONS`) live as
module-level constants. Promote to settings in a follow-up sweep.
"""
from __future__ import annotations

from uuid import uuid4

import structlog
from fastapi import APIRouter, File, HTTPException, UploadFile, status

from src.schemas.upload import UploadResponse
from src.services.upload_service import UploadData, UploadService, now_utc

logger = structlog.get_logger(__name__)


# TODO(post-sprint-5): promote to src/config.py.
_MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
_ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls"}
_PREVIEW_ROW_COUNT = 5


router = APIRouter(prefix="/uploads", tags=["uploads"])


@router.post("", response_model=UploadResponse)
async def upload_file(file: UploadFile = File(...)) -> UploadResponse:
    """Parse a CSV or XLSX upload, store it, return a preview + mapping."""
    filename = file.filename or ""
    extension = _extract_extension(filename)
    if extension not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"unsupported file type {extension!r}; "
                f"allowed: {sorted(_ALLOWED_EXTENSIONS)}"
            ),
        )

    content = await file.read()
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"file too large: {len(content)} bytes "
                f"(max {_MAX_UPLOAD_BYTES})"
            ),
        )
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="file is empty",
        )

    service = UploadService()
    try:
        if extension == ".csv":
            rows, columns = service.parse_csv(content)
        else:
            rows, columns = service.parse_xlsx(content)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"failed to parse file: {exc}",
        ) from exc

    column_mapping = service.auto_detect_columns(columns)
    upload_id = uuid4().hex
    service.store(
        UploadData(
            upload_id=upload_id,
            rows=rows,
            columns=columns,
            column_mapping=column_mapping,
            created_at=now_utc(),
        )
    )

    logger.info(
        "upload_stored",
        upload_id=upload_id,
        filename=filename,
        row_count=len(rows),
        column_count=len(columns),
    )

    return UploadResponse(
        upload_id=upload_id,
        row_count=len(rows),
        columns=columns,
        preview=rows[:_PREVIEW_ROW_COUNT],
        column_mapping=column_mapping,
    )


def _extract_extension(filename: str) -> str:
    dot = filename.rfind(".")
    if dot < 0:
        return ""
    return filename[dot:].lower()


__all__ = ["router"]
