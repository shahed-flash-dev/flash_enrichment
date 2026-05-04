"""Company model — keyed by domain so the cache survives across users.

Stores firmographics, tech stack, and pain signals as JSON blobs. Each
JSON column has its own meaning: details live in the agent code that
writes to and reads from these fields.
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from src.models.person import Person


class Company(Base, TimestampMixin):
    """A company record keyed by its primary domain (e.g. "acmecorp.com")."""

    __tablename__ = "companies"

    # Domain is the natural primary key — every enrichment query starts from one.
    domain: Mapped[str] = mapped_column(String(255), primary_key=True)

    name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    industry: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    employee_range: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    hq_location: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    founded_year: Mapped[Optional[int]] = mapped_column(nullable=True)

    # JSON blobs — each agent owns the schema of the field it writes.
    funding_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    tech_stack_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    pain_signals_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    news_json: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    sources_json: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)

    # Drives cache freshness checks (compared against settings.cache_*_days).
    last_enriched: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── Relationships ────────────────────────────────────────────────────
    people: Mapped[list["Person"]] = relationship(
        back_populates="company",
        cascade="all, delete-orphan",
    )
