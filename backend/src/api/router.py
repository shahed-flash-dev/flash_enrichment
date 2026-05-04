"""Main API router.

Mounts every feature router under `/api/v1`. Single import point that
`main.py` plugs into the FastAPI app.
"""
from __future__ import annotations

from fastapi import APIRouter

from src.api.chat import router as chat_router
from src.api.enrichment import router as enrichment_router
from src.api.health import router as health_router
from src.api.uploads import router as uploads_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health_router)
api_router.include_router(uploads_router)
api_router.include_router(enrichment_router)
api_router.include_router(chat_router)


__all__ = ["api_router"]
