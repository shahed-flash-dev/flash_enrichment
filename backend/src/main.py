"""FastAPI application entry point.

Defines the ASGI app, root health endpoints, CORS, and structured JSON
logging. Routers for individual feature areas are added in later sprints —
this module stays small on purpose.
"""
from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.router import api_router
from src.config import settings
from src.database import dispose_engine


def _configure_logging() -> None:
    """Configure structlog to emit JSON to stdout at the configured level."""
    log_level = getattr(logging, settings.log_level, logging.INFO)

    # Route stdlib logging through stdout at the chosen level so uvicorn's
    # logs (and anything using `logging.getLogger`) flow into the same sink.
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=log_level,
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


_configure_logging()
logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Application lifespan — runs once at startup, once at shutdown."""
    logger.info(
        "startup",
        service="flash-enrichment",
        environment=settings.environment,
        log_level=settings.log_level,
    )
    yield
    await dispose_engine()
    logger.info("shutdown", service="flash-enrichment")


app = FastAPI(
    title="Flash Enrichment API",
    version="0.1.0",
    description="Multi-agent B2B data enrichment platform.",
    lifespan=lifespan,
)

# CORS — wide open for development. In production this MUST be tightened
# to the actual frontend origin(s) via configuration.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount the versioned API surface (uploads / enrichment / chat / health).
app.include_router(api_router)


@app.get("/")
async def root() -> dict[str, str]:
    """Liveness ping — returns the service identifier."""
    return {"status": "ok", "service": "flash-enrichment"}


@app.get("/health")
async def health() -> dict[str, str]:
    """Health check.

    Returns placeholder values for the database and Redis connections;
    real checks land once the connection layer is wired up.
    """
    return {
        "status": "healthy",
        "database": "not_connected",
        "redis": "not_connected",
    }
