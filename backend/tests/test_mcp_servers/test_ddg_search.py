"""Tests for the DDG Search MCP server.

Every external boundary is mocked — the registry's `db_cache` call, the
`SearchProvider`, and the `DDGS` library. No live HTTP, no real DB, no
real DDG hits. The module-level rate limiter is reset between tests so
its state can't leak.
"""
from __future__ import annotations

from collections import deque
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.config import settings
from src.mcp_servers import ddg_search as ddg_module
from src.mcp_servers.ddg_search import (
    DDGSearchMCPServer,
    DDGSearchProvider,
    SearchProvider,
    _query_hash,
    _rate_limiter,
)
from src.schemas.common import MCPToolResponse


# ── Fixtures ─────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    """Start every test with a fresh rate-limiter window."""
    _rate_limiter._calls = deque()


def _registry_mock(
    mocker, *, lookup: MCPToolResponse, store: MCPToolResponse | None = None
) -> MagicMock:
    """Patch the registry that ddg_search imports lazily.

    Returns the patched `registry` object so individual tests can assert
    on its `call` invocations. The mock dispatches based on the action
    in the second positional arg so we can give different responses to
    `lookup_search` and `store_search`.
    """
    store = store or MCPToolResponse(status="success", duration_ms=0)

    async def _dispatch(tool_name: str, params: dict) -> MCPToolResponse:
        if params.get("action") == "lookup_search":
            return lookup
        if params.get("action") == "store_search":
            return store
        raise AssertionError(
            f"unexpected db_cache call: tool={tool_name} params={params}"
        )

    fake_registry = MagicMock()
    fake_registry.call = AsyncMock(side_effect=_dispatch)
    mocker.patch("src.mcp_servers.registry.registry", fake_registry)
    # ddg_search imports the symbol lazily inside _execute, but it
    # imports from src.mcp_servers.registry — same module path, so the
    # patch above is what actually gets dereferenced. Belt-and-braces:
    return fake_registry


class _RecordingProvider(SearchProvider):
    """Mock SearchProvider that records its last call and returns canned data."""

    def __init__(self, results: list[dict[str, str]]) -> None:
        self._results = results
        self.calls: list[tuple[str, int, str]] = []

    async def search(
        self, query: str, max_results: int, region: str
    ) -> list[dict[str, str]]:
        self.calls.append((query, max_results, region))
        return self._results


# ── Tests ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_cache_hit_returns_cached_results_and_skips_provider(mocker) -> None:
    """A cache hit must short-circuit: provider untouched, source='cache'."""
    cached = MCPToolResponse(
        status="success",
        data={
            "hit": True,
            "data": {
                "query_hash": "deadbeef",
                "query_text": "acme cto",
                "engine": "ddg",
                "results": [
                    {"title": "Acme Team", "url": "https://acme.io/team", "snippet": "..."},
                ],
            },
            "freshness": "fresh",
        },
        duration_ms=1,
    )
    fake_registry = _registry_mock(mocker, lookup=cached)
    provider = _RecordingProvider(results=[])

    response = await DDGSearchMCPServer(provider=provider).execute(
        {"query": "Acme CTO", "max_results": 5}
    )

    assert response.status == "success"
    assert response.data is not None
    assert response.data["source"] == "cache"
    assert response.data["total_results"] == 1
    assert response.data["results"][0]["title"] == "Acme Team"
    # Provider was never invoked, only one db_cache call (the lookup).
    assert provider.calls == []
    assert fake_registry.call.await_count == 1


@pytest.mark.asyncio
async def test_cache_miss_runs_live_search_and_stores_result(mocker) -> None:
    """Cache miss → provider invoked, store_search fired with mapped payload."""
    miss = MCPToolResponse(
        status="success",
        data={"hit": False},
        duration_ms=1,
    )
    fake_registry = _registry_mock(mocker, lookup=miss)
    provider = _RecordingProvider(
        results=[
            {"title": "T1", "url": "https://x/1", "snippet": "s1"},
            {"title": "T2", "url": "https://x/2", "snippet": "s2"},
        ]
    )

    response = await DDGSearchMCPServer(provider=provider).execute(
        {"query": "Acme CTO", "max_results": 5}
    )

    assert response.status == "success"
    assert response.data is not None
    assert response.data["source"] == "ddg"
    assert response.data["total_results"] == 2
    assert provider.calls == [("Acme CTO", 5, "wt-wt")]

    # The second registry call must be a store_search with normalised payload.
    assert fake_registry.call.await_count == 2
    store_call = fake_registry.call.await_args_list[1]
    assert store_call.args[0] == "db_cache"
    store_params = store_call.args[1]
    assert store_params["action"] == "store_search"
    assert store_params["data"]["engine"] == "ddg"
    assert store_params["data"]["query_text"] == "Acme CTO"
    assert store_params["data"]["query_hash"] == _query_hash("Acme CTO", "wt-wt")
    assert store_params["data"]["results_json"] == [
        {"title": "T1", "url": "https://x/1", "snippet": "s1"},
        {"title": "T2", "url": "https://x/2", "snippet": "s2"},
    ]


def test_query_hash_is_deterministic_and_normalises_query() -> None:
    """Same logical query → same hash; different region → different hash."""
    h1 = _query_hash("  Acme CTO  ", "wt-wt")
    h2 = _query_hash("acme cto", "wt-wt")
    h3 = _query_hash("acme cto", "us-en")

    assert h1 == h2  # whitespace + case folded
    assert h1 != h3  # region matters
    # SHA256 hex
    assert len(h1) == 64
    assert all(c in "0123456789abcdef" for c in h1)


@pytest.mark.asyncio
async def test_provider_error_is_returned_as_error_response(mocker) -> None:
    """Provider raising → base class catches → status='error', no leak."""
    miss = MCPToolResponse(status="success", data={"hit": False}, duration_ms=0)
    _registry_mock(mocker, lookup=miss)

    failing = MagicMock(spec=SearchProvider)
    failing.search = AsyncMock(side_effect=RuntimeError("ddg ratelimit"))

    response = await DDGSearchMCPServer(provider=failing).execute(
        {"query": "anything"}
    )

    assert response.status == "error"
    assert "RuntimeError" in (response.error_message or "")
    assert "ratelimit" in (response.error_message or "")


@pytest.mark.asyncio
async def test_empty_query_is_rejected_by_input_validation() -> None:
    """min_length=1 → empty string fails validation, base class wraps it."""
    response = await DDGSearchMCPServer(
        provider=_RecordingProvider(results=[])
    ).execute({"query": ""})

    assert response.status == "error"
    assert "invalid input" in (response.error_message or "")


@pytest.mark.asyncio
async def test_max_results_above_twenty_is_rejected() -> None:
    """le=20 → max_results=50 fails validation."""
    response = await DDGSearchMCPServer(
        provider=_RecordingProvider(results=[])
    ).execute({"query": "x", "max_results": 50})

    assert response.status == "error"
    assert "invalid input" in (response.error_message or "")


@pytest.mark.asyncio
async def test_results_have_normalised_shape_and_total_matches(mocker) -> None:
    """Each result has title/url/snippet; total_results reflects the count."""
    miss = MCPToolResponse(status="success", data={"hit": False}, duration_ms=0)
    _registry_mock(mocker, lookup=miss)
    provider = _RecordingProvider(
        results=[
            {"title": f"T{i}", "url": f"https://x/{i}", "snippet": f"s{i}"}
            for i in range(3)
        ]
    )

    response = await DDGSearchMCPServer(provider=provider).execute(
        {"query": "acme cto"}
    )

    assert response.data is not None
    assert response.data["total_results"] == 3
    assert response.data["query"] == "acme cto"
    for r in response.data["results"]:
        assert set(r.keys()) == {"title", "url", "snippet"}


@pytest.mark.asyncio
async def test_provider_is_swappable_via_constructor(mocker) -> None:
    """Inject a different SearchProvider — proves the abstraction works."""
    miss = MCPToolResponse(status="success", data={"hit": False}, duration_ms=0)
    _registry_mock(mocker, lookup=miss)

    class _AltProvider(SearchProvider):
        def __init__(self) -> None:
            self.invoked_with: tuple[str, int, str] | None = None

        async def search(
            self, query: str, max_results: int, region: str
        ) -> list[dict[str, str]]:
            self.invoked_with = (query, max_results, region)
            return [{"title": "alt", "url": "https://alt", "snippet": "from-alt"}]

    alt = _AltProvider()
    response = await DDGSearchMCPServer(provider=alt).execute(
        {"query": "swap test", "max_results": 7, "region": "uk-en"}
    )

    assert isinstance(alt, SearchProvider)
    assert alt.invoked_with == ("swap test", 7, "uk-en")
    assert response.data is not None
    assert response.data["results"][0]["snippet"] == "from-alt"


@pytest.mark.asyncio
async def test_region_is_passed_through_to_real_ddg_provider(mocker) -> None:
    """The default DDGSearchProvider must propagate `region` to the library."""
    miss = MCPToolResponse(status="success", data={"hit": False}, duration_ms=0)
    _registry_mock(mocker, lookup=miss)

    fake_ddgs_instance = MagicMock()
    fake_ddgs_instance.text = MagicMock(
        return_value=[{"title": "t", "href": "https://h", "body": "b"}]
    )
    fake_ddgs_cls = MagicMock()
    fake_ddgs_cls.return_value.__enter__ = MagicMock(return_value=fake_ddgs_instance)
    fake_ddgs_cls.return_value.__exit__ = MagicMock(return_value=None)

    # The provider imports DDGS lazily inside _search_sync, so patching
    # the module attribute on duckduckgo_search is the seam.
    mocker.patch("duckduckgo_search.DDGS", fake_ddgs_cls)

    response = await DDGSearchMCPServer(provider=DDGSearchProvider()).execute(
        {"query": "region test", "max_results": 4, "region": "us-en"}
    )

    assert response.status == "success"
    fake_ddgs_instance.text.assert_called_once_with(
        "region test", max_results=4, region="us-en"
    )
    # Library "href"/"body" must be remapped to "url"/"snippet".
    assert response.data is not None
    assert response.data["results"][0]["url"] == "https://h"
    assert response.data["results"][0]["snippet"] == "b"


@pytest.mark.asyncio
async def test_rate_limiter_waits_when_window_is_full(mocker) -> None:
    """When the deque already has `max_per_minute` recent calls, acquire
    must await `asyncio.sleep` instead of failing."""
    miss = MCPToolResponse(status="success", data={"hit": False}, duration_ms=0)
    _registry_mock(mocker, lookup=miss)

    # Pre-load the limiter so the next acquire is at capacity.
    import time as _time

    now = _time.monotonic()
    _rate_limiter._calls = deque(
        [now - 1.0] * settings.ddg_search_max_per_minute
    )

    sleep_mock = AsyncMock()
    mocker.patch("src.mcp_servers.ddg_search.asyncio.sleep", sleep_mock)

    provider = _RecordingProvider(
        results=[{"title": "t", "url": "u", "snippet": "s"}]
    )
    response = await DDGSearchMCPServer(provider=provider).execute(
        {"query": "rate test"}
    )

    assert response.status == "success"
    sleep_mock.assert_awaited()  # the limiter actually slept
    waited_for = sleep_mock.await_args.args[0]
    # Should be close to the remaining 59 seconds of the 60s window.
    assert 50.0 < waited_for <= 60.0


@pytest.mark.asyncio
async def test_cache_store_failure_is_non_fatal(mocker) -> None:
    """If `store_search` errors, the live results are still returned."""
    miss = MCPToolResponse(status="success", data={"hit": False}, duration_ms=0)
    store_err = MCPToolResponse(
        status="error",
        error_message="db down",
        duration_ms=0,
    )
    _registry_mock(mocker, lookup=miss, store=store_err)

    provider = _RecordingProvider(
        results=[{"title": "ok", "url": "https://ok", "snippet": "fine"}]
    )
    response = await DDGSearchMCPServer(provider=provider).execute(
        {"query": "still works"}
    )

    assert response.status == "success"
    assert response.data is not None
    assert response.data["source"] == "ddg"
    assert response.data["results"][0]["title"] == "ok"
