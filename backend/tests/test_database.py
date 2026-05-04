"""Tests for the async DB layer.

These tests intentionally never open a real connection — they verify the
*shape* of the engine/factory and use mocks to drive `get_db_session`.
That keeps the suite fast and decoupled from a running PostgreSQL.
"""
from __future__ import annotations

import inspect
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.config import settings
from src.database import (
    async_session_factory,
    dispose_engine,
    engine,
    get_db_session,
)


def test_engine_is_async_engine() -> None:
    """`engine` is an SQLAlchemy 2.0 AsyncEngine."""
    assert isinstance(engine, AsyncEngine)


def test_engine_url_matches_settings_database_url() -> None:
    """Engine URL is sourced from settings, not hardcoded."""
    # Compare via make_url so that password masking on str(URL) doesn't
    # cause a false negative.
    assert engine.url == make_url(settings.database_url)


def test_session_factory_is_an_async_sessionmaker() -> None:
    """The factory is an `async_sessionmaker`, not a sync one."""
    assert isinstance(async_session_factory, async_sessionmaker)


def test_session_factory_uses_async_session_class() -> None:
    """The factory produces AsyncSession instances (not sync Session)."""
    # `sessionmaker` stores `class_` as an attribute, not in `.kw`.
    assert async_session_factory.class_ is AsyncSession


def test_session_factory_does_not_expire_on_commit() -> None:
    """`expire_on_commit=False` is required for FastAPI-style usage."""
    assert async_session_factory.kw["expire_on_commit"] is False


def test_get_db_session_is_async_generator_function() -> None:
    """`get_db_session` is an async generator (FastAPI dependency shape)."""
    assert inspect.isasyncgenfunction(get_db_session)


@pytest.mark.asyncio
async def test_get_db_session_yields_session_and_commits(mocker) -> None:
    """On clean exit, `get_db_session` yields a session and commits it."""
    fake_session = MagicMock(spec=AsyncSession)
    fake_session.commit = AsyncMock()
    fake_session.rollback = AsyncMock()

    fake_cm = MagicMock()
    fake_cm.__aenter__ = AsyncMock(return_value=fake_session)
    fake_cm.__aexit__ = AsyncMock(return_value=None)

    mocker.patch("src.database.async_session_factory", return_value=fake_cm)

    gen = get_db_session()
    received = await gen.__anext__()

    assert received is fake_session

    # Drive the generator past the yield to trigger the commit branch.
    with pytest.raises(StopAsyncIteration):
        await gen.__anext__()

    fake_session.commit.assert_awaited_once()
    fake_session.rollback.assert_not_called()


@pytest.mark.asyncio
async def test_get_db_session_rolls_back_on_exception(mocker) -> None:
    """If the caller raises after the yield, the session is rolled back."""
    fake_session = MagicMock(spec=AsyncSession)
    fake_session.commit = AsyncMock()
    fake_session.rollback = AsyncMock()

    fake_cm = MagicMock()
    fake_cm.__aenter__ = AsyncMock(return_value=fake_session)
    fake_cm.__aexit__ = AsyncMock(return_value=None)

    mocker.patch("src.database.async_session_factory", return_value=fake_cm)

    gen = get_db_session()
    await gen.__anext__()

    boom = RuntimeError("simulated handler failure")
    with pytest.raises(RuntimeError):
        await gen.athrow(boom)

    fake_session.rollback.assert_awaited_once()
    fake_session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_dispose_engine_calls_engine_dispose(mocker) -> None:
    """`dispose_engine` delegates to `engine.dispose`.

    AsyncEngine attributes are read-only, so we replace the whole
    `engine` reference in the module namespace rather than patching
    `engine.dispose` directly.
    """
    fake_engine = MagicMock()
    fake_engine.dispose = AsyncMock()
    mocker.patch("src.database.engine", fake_engine)

    await dispose_engine()

    fake_engine.dispose.assert_awaited_once()
