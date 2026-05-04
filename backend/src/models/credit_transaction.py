"""CreditTransaction — append-only ledger of every change to a user's credits.

Positive `amount` adds credits, negative deducts. The user's
`credits_balance` is the running sum of these rows; the column on `users`
exists for fast reads but the ledger is the source of truth.
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.models.base import Base

if TYPE_CHECKING:
    from src.models.user import User


class CreditTransaction(Base):
    """One delta to a user's credit balance, with attribution."""

    __tablename__ = "credit_transactions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    # Positive = credit added (topup, refund, monthly reset).
    # Negative = credit deducted (enrichment cost).
    amount: Mapped[int] = mapped_column(nullable=False)

    # "enrichment", "topup", "monthly_reset", "refund", ...
    action_type: Mapped[str] = mapped_column(String(50), nullable=False)

    # Optional attribution — which lead and which agent caused this charge.
    lead_domain: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    agent: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # ── Relationships ────────────────────────────────────────────────────
    user: Mapped["User"] = relationship(back_populates="credit_transactions")
