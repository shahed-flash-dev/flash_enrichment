"""Versioned health endpoint mounted under `/api/v1/health`.

The legacy `/health` route stays in `main.py` for back-compat with
existing monitors. Production tooling that expects a versioned URL
hits this one.
"""
from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


__all__ = ["router"]
