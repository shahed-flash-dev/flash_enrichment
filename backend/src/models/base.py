"""SQLAlchemy declarative base + shared mixins.

All ORM models inherit from `Base`. Models that should track creation and
mutation timestamps should also inherit from `TimestampMixin` — this keeps
the timestamp columns in one place instead of being copy-pasted across
every table.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base class for all SQLAlchemy models in the project."""


class TimestampMixin:
    """Mixin that adds `created_at` and `updated_at` to a model.

    Both columns use server-side defaults (`now()`) so the database — not
    the application — owns the source of truth for timestamps. `updated_at`
    additionally uses `onupdate=func.now()` so any UPDATE refreshes it.

    Usage:
        class User(Base, TimestampMixin):
            ...
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
