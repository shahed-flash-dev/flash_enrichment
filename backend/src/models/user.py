"""User model — the account that owns uploaded leads, credits, and history."""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import CheckConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from src.models.credit_transaction import CreditTransaction
    from src.models.enrichment_log import EnrichmentLog


class User(Base, TimestampMixin):
    """A registered Flash Enrichment user account."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("credits_balance >= 0", name="ck_users_credits_balance_nonneg"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    # Free-form description of the user's product. Fed to the Product Fit
    # agent so outreach angles are tailored. Nullable until the user fills it in.
    product_description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    plan: Mapped[str] = mapped_column(String(20), default="free", nullable=False)
    credits_balance: Mapped[int] = mapped_column(default=100, nullable=False)

    # ── Relationships ────────────────────────────────────────────────────
    credit_transactions: Mapped[list["CreditTransaction"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    enrichment_logs: Mapped[list["EnrichmentLog"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
