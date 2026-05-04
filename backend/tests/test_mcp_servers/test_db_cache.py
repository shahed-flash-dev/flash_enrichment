"""Tests for the DB Cache MCP server.

The async session is mocked end-to-end — these tests verify the
freshness logic, dispatch wiring, and error handling without needing a
running PostgreSQL. The model integration tests (Sprint 1, Task 2)
already cover the live-DB path.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.config import settings
from src.mcp_servers.db_cache import DBCacheMCPServer
from src.models import Company, Person, SearchCache


def _make_session(query_result: object | None = None) -> MagicMock:
    """Build a mock AsyncSession that returns `query_result` from execute().

    `query_result` is what `result.scalar_one_or_none()` will return —
    typically a model instance, or None for "not found".
    """
    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=query_result)

    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.merge = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


def _patch_session_factory(mocker, session: MagicMock) -> MagicMock:
    """Patch async_session_factory to yield `session` from its async with."""
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=session)
    cm.__aexit__ = AsyncMock(return_value=None)
    return mocker.patch(
        "src.mcp_servers.db_cache.async_session_factory", return_value=cm
    )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ── lookup_company ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_lookup_company_returns_hit_false_when_not_found(mocker) -> None:
    """No row in companies → hit=False, no freshness, no data."""
    session = _make_session(query_result=None)
    _patch_session_factory(mocker, session)

    response = await DBCacheMCPServer().execute(
        {"action": "lookup_company", "domain": "missing.example"}
    )

    assert response.status == "success"
    assert response.data == {
        "hit": False,
        "data": None,
        "freshness": None,
        "age_days": None,
    }


@pytest.mark.asyncio
async def test_lookup_company_returns_fresh_when_recently_enriched(mocker) -> None:
    """Last enriched within the cache window → hit=True, freshness='fresh'."""
    company = Company(
        domain="acmecorp.com",
        name="Acme",
        last_enriched=_utcnow() - timedelta(days=1),
    )
    session = _make_session(query_result=company)
    _patch_session_factory(mocker, session)

    response = await DBCacheMCPServer().execute(
        {"action": "lookup_company", "domain": "acmecorp.com"}
    )

    assert response.status == "success"
    assert response.data is not None
    assert response.data["hit"] is True
    assert response.data["freshness"] == "fresh"
    assert response.data["age_days"] is not None
    assert response.data["age_days"] >= 0
    assert response.data["data"]["domain"] == "acmecorp.com"
    assert response.data["data"]["name"] == "Acme"


@pytest.mark.asyncio
async def test_lookup_company_returns_stale_between_1x_and_2x_window(mocker) -> None:
    """Age between cache_window and 2× window → hit=True, freshness='stale'."""
    age_days = settings.cache_firmographics_days + 5  # safely > 1×, well < 2×
    company = Company(
        domain="acmecorp.com",
        name="Acme",
        last_enriched=_utcnow() - timedelta(days=age_days),
    )
    session = _make_session(query_result=company)
    _patch_session_factory(mocker, session)

    response = await DBCacheMCPServer().execute(
        {"action": "lookup_company", "domain": "acmecorp.com"}
    )

    assert response.data is not None
    assert response.data["hit"] is True
    assert response.data["freshness"] == "stale"


@pytest.mark.asyncio
async def test_lookup_company_returns_expired_beyond_2x_window(mocker) -> None:
    """Age > 2× window → hit=False, freshness='expired'."""
    age_days = settings.cache_firmographics_days * 2 + 1
    company = Company(
        domain="acmecorp.com",
        name="Acme",
        last_enriched=_utcnow() - timedelta(days=age_days),
    )
    session = _make_session(query_result=company)
    _patch_session_factory(mocker, session)

    response = await DBCacheMCPServer().execute(
        {"action": "lookup_company", "domain": "acmecorp.com"}
    )

    assert response.data is not None
    assert response.data["hit"] is False
    assert response.data["freshness"] == "expired"


# ── lookup_person ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_lookup_person_returns_hit_when_role_matches(mocker) -> None:
    """A matching person within the contacts cache window → hit=True."""
    person = Person(
        id=1,
        company_domain="acmecorp.com",
        name="Priya Sharma",
        title="CTO",
        last_verified=_utcnow() - timedelta(days=1),
    )
    session = _make_session(query_result=person)
    _patch_session_factory(mocker, session)

    response = await DBCacheMCPServer().execute(
        {"action": "lookup_person", "domain": "acmecorp.com", "role": "CTO"}
    )

    assert response.status == "success"
    assert response.data is not None
    assert response.data["hit"] is True
    assert response.data["data"]["name"] == "Priya Sharma"
    assert response.data["data"]["title"] == "CTO"
    assert response.data["freshness"] == "fresh"


# ── lookup_search ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_lookup_search_returns_hit_when_not_expired(mocker) -> None:
    """Search row whose expires_at is in the future → hit=True."""
    entry = SearchCache(
        query_hash="abc123",
        query_text="acme cto",
        engine="ddg",
        results_json=[{"title": "t", "url": "u"}],
        expires_at=_utcnow() + timedelta(days=1),
    )
    session = _make_session(query_result=entry)
    _patch_session_factory(mocker, session)

    response = await DBCacheMCPServer().execute(
        {"action": "lookup_search", "query_hash": "abc123"}
    )

    assert response.data is not None
    assert response.data["hit"] is True
    assert response.data["data"]["query_hash"] == "abc123"
    assert response.data["data"]["results"] == [{"title": "t", "url": "u"}]


@pytest.mark.asyncio
async def test_lookup_search_returns_miss_when_expired(mocker) -> None:
    """Search row whose expires_at is in the past → hit=False, expired."""
    entry = SearchCache(
        query_hash="abc123",
        query_text="acme cto",
        engine="ddg",
        results_json=[],
        expires_at=_utcnow() - timedelta(days=1),
    )
    session = _make_session(query_result=entry)
    _patch_session_factory(mocker, session)

    response = await DBCacheMCPServer().execute(
        {"action": "lookup_search", "query_hash": "abc123"}
    )

    assert response.data is not None
    assert response.data["hit"] is False
    assert response.data["freshness"] == "expired"


# ── store_company ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_store_company_calls_merge_and_commit(mocker) -> None:
    """store_company merges a Company with last_enriched set, then commits."""
    session = _make_session(query_result=None)
    _patch_session_factory(mocker, session)

    response = await DBCacheMCPServer().execute(
        {
            "action": "store_company",
            "data": {"domain": "acmecorp.com", "name": "Acme"},
        }
    )

    assert response.status == "success"
    session.merge.assert_awaited_once()
    session.commit.assert_awaited_once()

    # Verify the merged instance carries the supplied fields plus a
    # freshly-stamped last_enriched.
    merged_arg = session.merge.await_args.args[0]
    assert isinstance(merged_arg, Company)
    assert merged_arg.domain == "acmecorp.com"
    assert merged_arg.name == "Acme"
    assert merged_arg.last_enriched is not None


# ── error wrapping ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_db_error_is_caught_and_returned_as_error_response(mocker) -> None:
    """A failure inside _execute (e.g. session.execute raising) becomes
    an error MCPToolResponse — never propagates out of `execute`."""
    session = MagicMock()
    session.execute = AsyncMock(side_effect=RuntimeError("connection lost"))
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    _patch_session_factory(mocker, session)

    response = await DBCacheMCPServer().execute(
        {"action": "lookup_company", "domain": "x.example"}
    )

    assert response.status == "error"
    assert "RuntimeError" in (response.error_message or "")
    assert "connection lost" in (response.error_message or "")
    # On the error path, _execute rolled back before re-raising so the
    # base class could catch and convert.
    session.rollback.assert_awaited_once()
    session.commit.assert_not_called()
