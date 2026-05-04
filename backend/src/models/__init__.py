"""ORM models package.

Importing this package is what gives Alembic visibility into every model:
the autogenerate machinery walks `Base.metadata`, but a class isn't
registered there until its module has been imported. So we eagerly import
all models here.
"""
from __future__ import annotations

from src.models.agent_instruction import AgentInstruction
from src.models.base import Base, TimestampMixin
from src.models.company import Company
from src.models.credit_transaction import CreditTransaction
from src.models.enrichment_log import EnrichmentLog
from src.models.person import Person
from src.models.search_cache import SearchCache
from src.models.tech_signature import TechSignature
from src.models.user import User

__all__ = [
    "AgentInstruction",
    "Base",
    "Company",
    "CreditTransaction",
    "EnrichmentLog",
    "Person",
    "SearchCache",
    "TechSignature",
    "TimestampMixin",
    "User",
]
