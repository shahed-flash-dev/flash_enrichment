"""Search-result cache — keyed by SHA256 of the query text + engine name.

Hashing the query keeps the PK small and uniform, while `query_text` keeps
the original query searchable for debugging. `expires_at` is indexed so
cleanup jobs can sweep stale rows efficiently.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base


class SearchCache(Base):
    """A cached search-engine response."""

    __tablename__ = "search_cache"
    __table_args__ = (
        Index("ix_search_cache_expires_at", "expires_at"),
    )

    # SHA256 hex digest of (engine + normalized query). 64 chars exactly.
    query_hash: Mapped[str] = mapped_column(String(64), primary_key=True)

    query_text: Mapped[str] = mapped_column(String(500), nullable=False)
    engine: Mapped[str] = mapped_column(String(20), default="ddg", nullable=False)
    results_json: Mapped[list] = mapped_column(JSON, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    # Set explicitly by the caller using settings.cache_search_days; no default.
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
