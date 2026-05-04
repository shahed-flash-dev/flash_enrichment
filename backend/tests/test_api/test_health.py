"""Tests for the root and health-check routes."""
from __future__ import annotations

import httpx
import pytest


@pytest.mark.asyncio
async def test_root_returns_ok(test_client: httpx.AsyncClient) -> None:
    """GET / returns 200 with the service identifier payload."""
    response = await test_client.get("/")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "flash-enrichment"}


@pytest.mark.asyncio
async def test_health_returns_healthy(test_client: httpx.AsyncClient) -> None:
    """GET /health returns 200 with placeholder dependency statuses."""
    response = await test_client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    # Placeholders until the real connection layer lands.
    assert body["database"] == "not_connected"
    assert body["redis"] == "not_connected"


@pytest.mark.asyncio
async def test_unknown_route_returns_404(test_client: httpx.AsyncClient) -> None:
    """An unmounted route surfaces FastAPI's default 404 response."""
    response = await test_client.get("/this-route-does-not-exist")

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_health_response_is_json(test_client: httpx.AsyncClient) -> None:
    """The health endpoint advertises JSON so clients can parse it directly."""
    response = await test_client.get("/health")

    assert response.headers["content-type"].startswith("application/json")
