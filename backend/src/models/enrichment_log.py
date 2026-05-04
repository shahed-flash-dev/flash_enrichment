"""EnrichmentLog — immutable audit row for every agent invocation.

Used by the Upgrader agent to score performance and propose instruction
revisions. `company_domain` is intentionally NOT a foreign key: enrichment
can run for a company that hasn't been written to the `companies` table
yet (or that gets evicted), and we want logs to survive either way.
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.models.base import Base

if TYPE_CHECKING:
    from src.models.user import User


class EnrichmentLog(Base):
    """One row per agent invocation that did real work."""

    __tablename__ = "enrichment_logs"
    __table_args__ = (
        CheckConstraint(
            "confidence IS NULL OR (confidence BETWEEN 0 AND 100)",
            name="ck_enrichment_logs_confidence_range",
        ),
        Index("ix_enrichment_logs_company_domain", "company_domain"),
        Index("ix_enrichment_logs_agent", "agent"),
        Index("ix_enrichment_logs_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    # Plain string — see module docstring on why this isn't an FK.
    company_domain: Mapped[str] = mapped_column(String(255), nullable=False)

    agent: Mapped[str] = mapped_column(String(50), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    result_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    confidence: Mapped[Optional[int]] = mapped_column(nullable=True)
    tokens_used: Mapped[Optional[int]] = mapped_column(nullable=True)
    credits_charged: Mapped[Optional[int]] = mapped_column(nullable=True)

    # Ordered breadcrumb of MCP-server calls — e.g. ["db_cache:miss", "ddg:ok"].
    method_log: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)

    instruction_version: Mapped[Optional[int]] = mapped_column(nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # ── Relationships ────────────────────────────────────────────────────
    user: Mapped["User"] = relationship(back_populates="enrichment_logs")
