"""DuckDuckGo search MCP server with cache-first lookup.

Flow on every call:

1.  Hash the (lowercased+trimmed query, region) pair.
2.  Ask the `db_cache` MCP server for a stored hit. If found and not
    expired → return it as `source="cache"`. The DDG provider is never
    invoked and the rate limiter is not consumed.
3.  On miss: acquire a slot from the module-level rate limiter (max
    `settings.ddg_search_max_per_minute` calls per rolling 60s),
    delegate to the configured `SearchProvider`, then fire-and-forget
    a `store_search` so the next caller hits the cache.

Provider abstraction: the actual DDG library is hidden behind
`SearchProvider`. Swapping in SerpAPI / Serper.dev later is a one-line
change in the constructor — agents don't move.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from abc import ABC, abstractmethod
from collections import deque
from typing import Any, ClassVar, Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field

from src.config import settings
from src.mcp_servers.base_mcp_server import BaseMCPServer

logger = structlog.get_logger(__name__)


# ── Schemas ──────────────────────────────────────────────────────────────


class DDGSearchInput(BaseModel):
    """Input for the ddg_search tool."""

    model_config = ConfigDict(from_attributes=True)

    query: str = Field(..., min_length=1, max_length=500)
    max_results: int = Field(default=5, ge=1, le=20)
    region: str = Field(
        default="wt-wt",
        description="DDG region code, e.g. 'wt-wt' (worldwide), 'us-en', 'uk-en'.",
    )


class DDGSearchResult(BaseModel):
    """A single search result, normalised across providers."""

    model_config = ConfigDict(from_attributes=True)

    title: str
    url: str
    snippet: str


class DDGSearchOutput(BaseModel):
    """Output of the ddg_search tool."""

    model_config = ConfigDict(from_attributes=True)

    results: list[DDGSearchResult]
    query: str
    total_results: int
    source: Literal["cache", "ddg"]


# ── Provider abstraction ─────────────────────────────────────────────────


class SearchProvider(ABC):
    """Abstract search backend. Implementations return raw result dicts.

    Each dict MUST have the keys `title`, `url`, `snippet`. Providers are
    responsible for mapping their underlying library's keys to this
    shape — the MCP server stays library-agnostic.
    """

    @abstractmethod
    async def search(
        self, query: str, max_results: int, region: str
    ) -> list[dict[str, str]]:
        """Run a search and return at most `max_results` normalised hits."""


class DDGSearchProvider(SearchProvider):
    """Concrete provider backed by the `duckduckgo_search` library.

    The library's `DDGS` class is synchronous, so the actual call runs
    inside `asyncio.to_thread` to avoid blocking the event loop.
    """

    async def search(
        self, query: str, max_results: int, region: str
    ) -> list[dict[str, str]]:
        return await asyncio.to_thread(self._search_sync, query, max_results, region)

    @staticmethod
    def _search_sync(
        query: str, max_results: int, region: str
    ) -> list[dict[str, str]]:
        # Imported lazily so the dependency is only required at call
        # time — keeps test imports fast and lets unit tests patch the
        # symbol without paying the import cost.
        from duckduckgo_search import DDGS

        with DDGS() as ddgs:
            raw = ddgs.text(query, max_results=max_results, region=region)
        return [
            {
                "title": r.get("title", ""),
                # Library uses "href" / "body" — normalise here.
                "url": r.get("href", ""),
                "snippet": r.get("body", ""),
            }
            for r in (raw or [])
        ]


# ── Rate limiter ─────────────────────────────────────────────────────────


class _RateLimiter:
    """Sliding-window rate limiter shared across all DDG calls.

    Tracks call timestamps in a deque. `acquire()` prunes entries older
    than `window_seconds`, sleeps until a slot opens if at capacity, and
    records the new call. The `asyncio.Lock` ensures two concurrent
    coroutines can't both pass the capacity check simultaneously.
    """

    def __init__(self, max_per_window: int, window_seconds: float = 60.0) -> None:
        self._max = max_per_window
        self._window = window_seconds
        self._calls: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            self._prune(now)
            if len(self._calls) >= self._max:
                wait = self._window - (now - self._calls[0])
                if wait > 0:
                    logger.info(
                        "ddg_rate_limit_wait",
                        seconds=round(wait, 2),
                        in_window=len(self._calls),
                    )
                    await asyncio.sleep(wait)
                    now = time.monotonic()
                    self._prune(now)
            self._calls.append(now)

    def _prune(self, now: float) -> None:
        cutoff = now - self._window
        while self._calls and self._calls[0] <= cutoff:
            self._calls.popleft()


# Module-level singleton. All concurrent enrichment jobs share this
# budget — DDG rate limits are server-side, not per-request.
_rate_limiter = _RateLimiter(max_per_window=settings.ddg_search_max_per_minute)


# ── MCP server ───────────────────────────────────────────────────────────


def _query_hash(query: str, region: str) -> str:
    """Stable cache key for a (query, region) pair.

    Lowercases and trims the query so trivial variants share a cache
    entry; region is included verbatim because different regions return
    different results.
    """
    normalised = f"{query.lower().strip()}|{region}"
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


class DDGSearchMCPServer(BaseMCPServer):
    """The ddg_search tool. Cache-first; falls through to a `SearchProvider`."""

    name: ClassVar[str] = "ddg_search"
    description: ClassVar[str] = (
        "Search the web using DuckDuckGo. Results are cached — repeated "
        "queries within the cache window return instantly."
    )
    input_schema: ClassVar[type[BaseModel]] = DDGSearchInput
    output_schema: ClassVar[type[BaseModel]] = DDGSearchOutput

    def __init__(self, provider: SearchProvider | None = None) -> None:
        # Default to the real DDG provider; tests inject a mock.
        self._provider: SearchProvider = provider or DDGSearchProvider()

    async def _execute(self, params: DDGSearchInput) -> DDGSearchOutput:  # type: ignore[override]
        query_hash = _query_hash(params.query, params.region)

        # Imported lazily to avoid an import cycle at module-load time:
        # `__init__.py` registers servers in order, and pulling the
        # registry symbol at call time keeps that wiring decoupled.
        from src.mcp_servers.registry import registry

        # ── Step 1: cache lookup ────────────────────────────────────────
        cache_resp = await registry.call(
            "db_cache",
            {"action": "lookup_search", "query_hash": query_hash},
        )
        if (
            cache_resp.status == "success"
            and cache_resp.data is not None
            and cache_resp.data.get("hit") is True
        ):
            cached_results = (cache_resp.data.get("data") or {}).get("results") or []
            results = [DDGSearchResult(**r) for r in cached_results]
            logger.info(
                "ddg_search_cache_hit",
                query_hash=query_hash,
                count=len(results),
            )
            return DDGSearchOutput(
                results=results,
                query=params.query,
                total_results=len(results),
                source="cache",
            )

        # ── Step 2: live search (rate-limited) ─────────────────────────
        await _rate_limiter.acquire()
        raw_results = await self._provider.search(
            params.query, params.max_results, params.region
        )
        results = [DDGSearchResult(**r) for r in raw_results]
        logger.info(
            "ddg_search_live",
            query_hash=query_hash,
            count=len(results),
            region=params.region,
        )

        # ── Step 3: store (non-fatal on failure) ───────────────────────
        store_resp = await registry.call(
            "db_cache",
            {
                "action": "store_search",
                "data": {
                    "query_hash": query_hash,
                    "query_text": params.query,
                    "engine": "ddg",
                    "results_json": [r.model_dump() for r in results],
                },
            },
        )
        if store_resp.status != "success":
            # A successful search that fails to cache is still a successful
            # search. Log loudly, return the data anyway.
            logger.warning(
                "ddg_search_cache_store_failed",
                query_hash=query_hash,
                error=store_resp.error_message,
            )

        return DDGSearchOutput(
            results=results,
            query=params.query,
            total_results=len(results),
            source="ddg",
        )


# Re-export the helpers tests need to poke at without reaching for
# private attributes via `_module._foo`.
__all__ = [
    "DDGSearchInput",
    "DDGSearchMCPServer",
    "DDGSearchOutput",
    "DDGSearchProvider",
    "DDGSearchResult",
    "SearchProvider",
    "_query_hash",
    "_rate_limiter",
]
