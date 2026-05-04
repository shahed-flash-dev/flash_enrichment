"""Shared pytest fixtures.

Two fixtures live here for now:

- `test_client` — an `httpx.AsyncClient` wired to the FastAPI app via
  `ASGITransport`, so tests exercise the real ASGI stack (routing,
  middleware, exception handlers) without a network socket.
- `settings` — a fresh `Settings` instance scoped to the test, so a test
  can inspect or override config without leaking into other tests.
"""
from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio

from src.config import Settings
from src.main import app


@pytest_asyncio.fixture
async def test_client() -> AsyncIterator[httpx.AsyncClient]:
    """Async HTTP client bound directly to the FastAPI ASGI app."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        yield client


@pytest.fixture
def settings() -> Settings:
    """Fresh Settings instance for tests that need to inspect config.

    Returning a new instance — rather than the module-level singleton —
    keeps test-local overrides from bleeding into other tests.
    """
    return Settings()
