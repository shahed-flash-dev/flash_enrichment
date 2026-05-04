"""AgentInstruction — versioned prompts/playbooks for each agent.

The Upgrader agent proposes new versions; a human reviewer flips `active`.
At any moment exactly one row per `agent_name` should have `active=True`,
but that invariant is enforced in the service layer (single-active is
awkward to express as a single DB constraint without partial-unique
indexes, which we may add later as an optimization).
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, DateTime, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base


class AgentInstruction(Base):
    """One version of one agent's instructions."""

    __tablename__ = "agent_instructions"
    __table_args__ = (
        UniqueConstraint(
            "agent_name", "version", name="uq_agent_instructions_agent_version"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    agent_name: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    version: Mapped[int] = mapped_column(index=True, nullable=False)

    # Ordered list of instruction steps; structure is owned by the agent.
    steps_json: Mapped[list] = mapped_column(JSON, nullable=False)

    active: Mapped[bool] = mapped_column(default=False, nullable=False)

    # Aggregate stats produced by the Upgrader (success_rate, avg_confidence, ...).
    performance_stats_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
