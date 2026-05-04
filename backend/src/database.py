"""Async database layer.

Owns the singleton `AsyncEngine`, the `async_sessionmaker`, and the
FastAPI-friendly `get_db_session` dependency. Importing this module is
cheap: `create_async_engine` does not open a connection — pooling kicks
in lazily on first use, so test suites and short-lived scripts pay
nothing for importing this.

Session lifecycle in `get_db_session`:
    - yield a session inside an `async with` (so close happens reliably)
    - on clean exit: commit
    - on any exception: rollback, then re-raise
"""
from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.config import settings

# Single application-wide async engine. The URL comes from settings —
# never hardcode it. `future=True` is the default in SQLAlchemy 2.0 but
# we set it explicitly to make the assumption visible to readers.
engine: AsyncEngine = create_async_engine(
    settings.database_url,
    future=True,
    pool_pre_ping=True,
)

# Session factory. `expire_on_commit=False` is the right default for
# async/FastAPI: it stops attribute access from triggering a fresh
# implicit IO after a commit, which would otherwise blow up if the
# session is already closed.
async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
    autocommit=False,
)


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI-compatible async session dependency.

    Yields a session, commits if the caller returns cleanly, rolls back
    if any exception escapes, and always closes via the `async with`.

    Usage in a route:
        @app.get("/things")
        async def list_things(db: AsyncSession = Depends(get_db_session)):
            ...
    """
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def dispose_engine() -> None:
    """Close all connections in the engine's pool.

    Call this once during application shutdown — it's wired into the
    FastAPI lifespan in `src.main`. Safe to call multiple times; SQLAlchemy
    creates a fresh pool on demand if the engine is used again afterwards.
    """
    await engine.dispose()
