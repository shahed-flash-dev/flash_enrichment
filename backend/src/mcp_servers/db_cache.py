"""DB Cache MCP server — the first tool every agent calls.

Wraps reads and writes against the `companies`, `people`, and
`search_cache` tables behind a single uniform interface. Every action is
self-contained: the server opens its own session via
`async_session_factory`, commits/rolls back, and closes — it does NOT
piggyback on a request-scoped FastAPI session.

Freshness model (per the project spec):

- `age_days <= cache_window`        → "fresh", hit=True
- `cache_window < age <= 2 × window`→ "stale", hit=True (caller decides)
- `age > 2 × window` or NULL or row absent → "expired" (or no value), hit=False
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.database import async_session_factory
from src.mcp_servers.base_mcp_server import BaseMCPServer
from src.models import Company, Person, SearchCache

# Action literals — declared once so the input schema and the dispatcher
# can't drift apart.
DBCacheAction = Literal[
    "lookup_company",
    "lookup_person",
    "store_company",
    "store_person",
    "lookup_search",
    "store_search",
]

Freshness = Literal["fresh", "stale", "expired"]


class DBCacheInput(BaseModel):
    """Input for the db_cache tool. Most fields are action-specific."""

    model_config = ConfigDict(from_attributes=True)

    action: DBCacheAction
    domain: Optional[str] = None
    role: Optional[str] = None
    query_hash: Optional[str] = None
    data: Optional[dict[str, Any]] = None


class DBCacheOutput(BaseModel):
    """Uniform output shape across every action."""

    model_config = ConfigDict(from_attributes=True)

    hit: bool
    data: Optional[dict[str, Any]] = None
    freshness: Optional[Freshness] = None
    age_days: Optional[int] = None


def _now_utc() -> datetime:
    """Tz-aware UTC now. Wrapped so tests can monkeypatch easily later."""
    return datetime.now(timezone.utc)


def _classify_freshness(
    last_touched: Optional[datetime], window_days: int
) -> tuple[Freshness, Optional[int]]:
    """Return `(freshness, age_days)` for a `last_touched` timestamp.

    NULL `last_touched` is treated as "expired" with no age — semantically
    "we don't know when this was last enriched, treat as stale data".
    """
    if last_touched is None:
        return "expired", None

    # Normalise tz: rows written with `func.now()` are tz-aware; defensively
    # handle naive timestamps from SQLite or older inserts.
    if last_touched.tzinfo is None:
        last_touched = last_touched.replace(tzinfo=timezone.utc)

    age_days = (_now_utc() - last_touched).days
    if age_days <= window_days:
        return "fresh", age_days
    if age_days <= 2 * window_days:
        return "stale", age_days
    return "expired", age_days


class DBCacheMCPServer(BaseMCPServer):
    """The db_cache tool. See module docstring for the freshness model."""

    name = "db_cache"
    description = (
        "Look up or store cached enrichment data (companies, people, "
        "search results) keyed by domain or query hash. Always call this "
        "BEFORE any external search or crawl."
    )
    input_schema = DBCacheInput
    output_schema = DBCacheOutput

    async def _execute(self, params: DBCacheInput) -> DBCacheOutput:  # type: ignore[override]
        # Each call is self-contained: own session, own transaction.
        async with async_session_factory() as session:
            try:
                result = await self._dispatch(session, params)
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise

    async def _dispatch(
        self, session: AsyncSession, params: DBCacheInput
    ) -> DBCacheOutput:
        match params.action:
            case "lookup_company":
                return await self._lookup_company(session, params)
            case "lookup_person":
                return await self._lookup_person(session, params)
            case "lookup_search":
                return await self._lookup_search(session, params)
            case "store_company":
                return await self._store_company(session, params)
            case "store_person":
                return await self._store_person(session, params)
            case "store_search":
                return await self._store_search(session, params)

    # ── Lookups ──────────────────────────────────────────────────────────

    async def _lookup_company(
        self, session: AsyncSession, params: DBCacheInput
    ) -> DBCacheOutput:
        if not params.domain:
            raise ValueError("lookup_company requires `domain`")

        result = await session.execute(
            select(Company).where(Company.domain == params.domain)
        )
        company = result.scalar_one_or_none()
        if company is None:
            return DBCacheOutput(hit=False)

        freshness, age_days = _classify_freshness(
            company.last_enriched, settings.cache_firmographics_days
        )
        if freshness == "expired":
            return DBCacheOutput(
                hit=False, freshness="expired", age_days=age_days
            )

        return DBCacheOutput(
            hit=True,
            data=_company_to_dict(company),
            freshness=freshness,
            age_days=age_days,
        )

    async def _lookup_person(
        self, session: AsyncSession, params: DBCacheInput
    ) -> DBCacheOutput:
        if not params.domain or not params.role:
            raise ValueError("lookup_person requires `domain` and `role`")

        # Substring match on title — cheap and good enough for MVP.
        # Picks the most recently verified row when several match.
        result = await session.execute(
            select(Person)
            .where(
                Person.company_domain == params.domain,
                func.lower(Person.title).contains(params.role.lower()),
            )
            .order_by(Person.last_verified.desc().nullslast())
            .limit(1)
        )
        person = result.scalar_one_or_none()
        if person is None:
            return DBCacheOutput(hit=False)

        freshness, age_days = _classify_freshness(
            person.last_verified, settings.cache_contacts_days
        )
        if freshness == "expired":
            return DBCacheOutput(
                hit=False, freshness="expired", age_days=age_days
            )

        return DBCacheOutput(
            hit=True,
            data=_person_to_dict(person),
            freshness=freshness,
            age_days=age_days,
        )

    async def _lookup_search(
        self, session: AsyncSession, params: DBCacheInput
    ) -> DBCacheOutput:
        if not params.query_hash:
            raise ValueError("lookup_search requires `query_hash`")

        result = await session.execute(
            select(SearchCache).where(SearchCache.query_hash == params.query_hash)
        )
        entry = result.scalar_one_or_none()
        if entry is None:
            return DBCacheOutput(hit=False)

        expires_at = entry.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        if expires_at <= _now_utc():
            return DBCacheOutput(hit=False, freshness="expired")

        return DBCacheOutput(
            hit=True,
            data={
                "query_hash": entry.query_hash,
                "query_text": entry.query_text,
                "engine": entry.engine,
                "results": entry.results_json,
            },
            freshness="fresh",
        )

    # ── Stores ───────────────────────────────────────────────────────────

    async def _store_company(
        self, session: AsyncSession, params: DBCacheInput
    ) -> DBCacheOutput:
        if not params.data or "domain" not in params.data:
            raise ValueError("store_company requires `data` with a `domain` key")

        kwargs = {k: v for k, v in params.data.items()}
        kwargs["last_enriched"] = _now_utc()
        await session.merge(Company(**kwargs))
        return DBCacheOutput(hit=True)

    async def _store_person(
        self, session: AsyncSession, params: DBCacheInput
    ) -> DBCacheOutput:
        if not params.data or "company_domain" not in params.data:
            raise ValueError(
                "store_person requires `data` with a `company_domain` key"
            )

        kwargs = {k: v for k, v in params.data.items()}
        kwargs["last_verified"] = _now_utc()
        await session.merge(Person(**kwargs))
        return DBCacheOutput(hit=True)

    async def _store_search(
        self, session: AsyncSession, params: DBCacheInput
    ) -> DBCacheOutput:
        if not params.data or "query_hash" not in params.data:
            raise ValueError(
                "store_search requires `data` with a `query_hash` key"
            )

        kwargs = {k: v for k, v in params.data.items()}
        kwargs.setdefault(
            "expires_at",
            _now_utc() + timedelta(days=settings.cache_search_days),
        )
        await session.merge(SearchCache(**kwargs))
        return DBCacheOutput(hit=True)


# ── Row → dict helpers ───────────────────────────────────────────────────


def _company_to_dict(company: Company) -> dict[str, Any]:
    return {
        "domain": company.domain,
        "name": company.name,
        "industry": company.industry,
        "employee_range": company.employee_range,
        "hq_location": company.hq_location,
        "founded_year": company.founded_year,
        "funding": company.funding_json,
        "tech_stack": company.tech_stack_json,
        "pain_signals": company.pain_signals_json,
        "news": company.news_json,
        "sources": company.sources_json,
        "last_enriched": (
            company.last_enriched.isoformat() if company.last_enriched else None
        ),
    }


def _person_to_dict(person: Person) -> dict[str, Any]:
    return {
        "id": person.id,
        "company_domain": person.company_domain,
        "name": person.name,
        "title": person.title,
        "department": person.department,
        "seniority": person.seniority,
        "email": person.email,
        "email_confidence": person.email_confidence,
        "linkedin_url": person.linkedin_url,
        "phone": person.phone,
        "source_url": person.source_url,
        "last_verified": (
            person.last_verified.isoformat() if person.last_verified else None
        ),
    }
