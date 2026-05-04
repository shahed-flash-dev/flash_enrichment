"""Person model — a contact at a Company, keyed by surrogate id.

A person belongs to exactly one company (FK on `company_domain`). Email
fields carry both the address and a 0-100 confidence score produced by
the email-verification agent.
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from src.models.company import Company


class Person(Base, TimestampMixin):
    """A contact at a company (typically a target persona for outreach)."""

    __tablename__ = "people"
    __table_args__ = (
        CheckConstraint(
            "email_confidence IS NULL OR (email_confidence BETWEEN 0 AND 100)",
            name="ck_people_email_confidence_range",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    company_domain: Mapped[str] = mapped_column(
        String(255),
        ForeignKey("companies.domain", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    department: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Free text bucket: C-suite, VP, Director, Manager, IC, etc.
    seniority: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    email_confidence: Mapped[Optional[int]] = mapped_column(nullable=True)

    linkedin_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    source_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    last_verified: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── Relationships ────────────────────────────────────────────────────
    company: Mapped["Company"] = relationship(back_populates="people")
