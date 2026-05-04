"""TechSignature — patterns used by the tech-stack detection MCP server.

A signature says "if you see this pattern in this kind of evidence, count
that as detection of `tech_name` with this confidence weight". Loaded from
`data/tech_signatures.json` at startup; runtime mutations come only via
the Upgrader → human-approval workflow.
"""
from __future__ import annotations

from sqlalchemy import CheckConstraint, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base


class TechSignature(Base):
    """A single detection signature for a piece of technology."""

    __tablename__ = "tech_signatures"
    __table_args__ = (
        CheckConstraint(
            "confidence_weight BETWEEN 0 AND 100",
            name="ck_tech_signatures_confidence_weight_range",
        ),
        Index("ix_tech_signatures_category", "category"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tech_name: Mapped[str] = mapped_column(String(100), index=True, nullable=False)

    # Free-form bucket: CRM, Analytics, CDN, Auth, ...
    category: Mapped[str] = mapped_column(String(50), nullable=False)

    # Where to look: html, script, header, cookie, dns, meta.
    detection_type: Mapped[str] = mapped_column(String(20), nullable=False)

    # The actual matcher — regex or plain string, interpreted by detection_type.
    pattern: Mapped[str] = mapped_column(String(500), nullable=False)

    confidence_weight: Mapped[int] = mapped_column(default=80, nullable=False)
