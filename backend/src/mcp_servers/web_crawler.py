"""Web Crawler MCP server.

Two execution modes plus an auto-detect that picks between them:

- **light**: a single async HTTP GET via `httpx`. Fast, cheap, and good
  for ~70% of public marketing sites (static HTML, WordPress, server-
  rendered pages).
- **heavy**: a real headless Chromium navigation via Playwright. Necessary
  for SPAs (React/Vue/Angular) that ship a near-empty HTML shell and hydrate
  the DOM via JavaScript.
- **auto**: try light first; if the response *looks* JS-shaped, retry once
  with heavy. Never retries on non-200 — server errors aren't a rendering
  problem.

HTML extraction uses the stdlib (`re` + `html.unescape`) on purpose: no
BeautifulSoup, no lxml. We don't need a full parser — we need title,
metas, scripts, and a denoised text blob.
"""
from __future__ import annotations

import html as _html_stdlib
import random
import re
import time
from typing import Any, Literal, Optional

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, Field

from src.mcp_servers.base_mcp_server import BaseMCPServer

logger = structlog.get_logger(__name__)


# ── Module constants ──────────────────────────────────────────────────────


# Realistic, recent desktop/mobile UA strings. Both light and heavy modes
# pick from the same pool so a single auto-retry doesn't change identity
# mid-crawl from the target server's perspective.
_USER_AGENTS: list[str] = [
    # Chrome / Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    # Chrome / macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    # Firefox / Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) "
    "Gecko/20100101 Firefox/125.0",
    # Firefox / macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.4; rv:125.0) "
    "Gecko/20100101 Firefox/125.0",
    # Safari / macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    # Safari / iOS
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 "
    "Safari/604.1",
]


def _random_user_agent() -> str:
    """Pick a UA string at random for this request."""
    return random.choice(_USER_AGENTS)


# ── HTML extraction helpers (module-level for direct unit testing) ───────


_BLOCK_TAGS = ("script", "style", "nav", "footer", "header")


def _strip_to_text(raw_html: str) -> str:
    """Return a denoised text blob from an HTML document.

    1. Strip everything inside `<script>`, `<style>`, `<nav>`, `<footer>`,
       `<header>` (these are noise for content extraction).
    2. Strip remaining HTML tags.
    3. Decode HTML entities (`&amp;`, `&nbsp;`, numeric refs, …).
    4. Collapse whitespace.
    """
    for tag in _BLOCK_TAGS:
        raw_html = re.sub(
            rf"<{tag}\b[^>]*>.*?</{tag}>",
            " ",
            raw_html,
            flags=re.DOTALL | re.IGNORECASE,
        )

    text = re.sub(r"<[^>]+>", " ", raw_html)
    text = _html_stdlib.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _strip_tags(fragment: str) -> str:
    """Strip tags from a small fragment without removing block content."""
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = _html_stdlib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_title(raw_html: str) -> Optional[str]:
    match = re.search(
        r"<title[^>]*>(.*?)</title>", raw_html, flags=re.DOTALL | re.IGNORECASE
    )
    if not match:
        return None
    return _html_stdlib.unescape(match.group(1)).strip() or None


def _extract_meta_tags(raw_html: str) -> dict[str, str]:
    """Extract `<meta name=... content=...>` and `<meta property=... content=...>`.

    Handles both attribute orders (key-then-content and content-then-key).
    First writer wins on duplicate keys.
    """
    out: dict[str, str] = {}

    patterns = (
        # name="..." ... content="..."
        (
            r'<meta\s+[^>]*?name=["\']([^"\']+)["\'][^>]*?content=["\']([^"\']*)["\']',
            False,
        ),
        # content="..." ... name="..."
        (
            r'<meta\s+[^>]*?content=["\']([^"\']*)["\'][^>]*?name=["\']([^"\']+)["\']',
            True,
        ),
        # property="..." ... content="..."   (Open Graph et al.)
        (
            r'<meta\s+[^>]*?property=["\']([^"\']+)["\'][^>]*?content=["\']([^"\']*)["\']',
            False,
        ),
        # content="..." ... property="..."
        (
            r'<meta\s+[^>]*?content=["\']([^"\']*)["\'][^>]*?property=["\']([^"\']+)["\']',
            True,
        ),
    )

    for pattern, swapped in patterns:
        for match in re.finditer(pattern, raw_html, flags=re.IGNORECASE):
            if swapped:
                key, value = match.group(2), match.group(1)
            else:
                key, value = match.group(1), match.group(2)
            out.setdefault(key, _html_stdlib.unescape(value))

    return out


def _extract_script_sources(raw_html: str) -> list[str]:
    """Return every `src` attribute on a `<script>` tag, in document order."""
    return [
        m.group(1)
        for m in re.finditer(
            r'<script\s+[^>]*?src=["\']([^"\']+)["\']',
            raw_html,
            flags=re.IGNORECASE,
        )
    ]


def _extract_content(raw_html: str) -> dict[str, Any]:
    """Bundle title, meta_tags, script_sources, and cleaned text."""
    return {
        "title": _extract_title(raw_html),
        "meta_tags": _extract_meta_tags(raw_html),
        "script_sources": _extract_script_sources(raw_html),
        "text": _strip_to_text(raw_html),
    }


def _should_retry_heavy(raw_html: str, status_code: int) -> bool:
    """Decide whether a light-mode response looks like an unrendered SPA.

    Returns False for non-200 responses (those are server errors, not
    rendering failures — retrying with a browser would just waste time).
    """
    if status_code != 200:
        return False

    body_text = _strip_to_text(raw_html)
    body_len = len(body_text)

    # 1) Suspiciously empty page.
    if body_len < 500:
        return True

    # 2) Explicit "JS required" prompt visible to humans.
    lowered = raw_html.lower()
    if "enable javascript" in lowered or "requires javascript" in lowered:
        return True

    # 3) <noscript> with substantial fallback content (>100 chars).
    noscript_match = re.search(
        r"<noscript[^>]*>(.*?)</noscript>",
        raw_html,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if noscript_match:
        inner = _strip_tags(noscript_match.group(1))
        if len(inner) > 100:
            return True

    # 4) SPA shell hint: __next/app/root container with little body text.
    if re.search(r"id=[\"'](?:__next|app|root)[\"']", raw_html, re.IGNORECASE):
        if body_len < 200:
            return True

    return False


# ── Pydantic input/output schemas ────────────────────────────────────────


class WebCrawlInput(BaseModel):
    """Parameters for a single web-crawl call."""

    model_config = ConfigDict(from_attributes=True)

    url: str
    mode: Literal["auto", "light", "heavy"] = "auto"
    extract: Literal["text", "html", "both"] = "both"
    timeout_seconds: int = Field(default=10, ge=1, le=30)


class WebCrawlOutput(BaseModel):
    """Structured result for one crawl."""

    model_config = ConfigDict(from_attributes=True)

    url: str
    status_code: int
    mode_used: Literal["light", "heavy"]
    text: Optional[str] = None
    html: Optional[str] = None
    title: Optional[str] = None
    meta_tags: dict[str, str] = Field(default_factory=dict)
    script_sources: list[str] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    cookies: dict[str, str] = Field(default_factory=dict)
    fetch_time_ms: int


# ── The MCP server ───────────────────────────────────────────────────────


class WebCrawlerMCPServer(BaseMCPServer):
    """Fetch and extract content from a URL.

    See module docstring for mode semantics. The base class handles
    validation/timing/error/log; this subclass only implements the actual
    network and extraction work in `_execute`.
    """

    name = "web_crawl"
    description = (
        "Fetch and extract content from a URL. Supports static pages "
        "(light mode) and JS-rendered SPAs (heavy mode via headless "
        "browser). Use mode='auto' to try light first and only fall "
        "back to heavy when the page needs JavaScript."
    )
    input_schema = WebCrawlInput
    output_schema = WebCrawlOutput

    async def _execute(self, params: WebCrawlInput) -> WebCrawlOutput:  # type: ignore[override]
        if params.mode == "light":
            return self._apply_extract_filter(
                await self._fetch_light(params), params.extract
            )

        if params.mode == "heavy":
            return self._apply_extract_filter(
                await self._fetch_heavy(params), params.extract
            )

        # mode == "auto": try light first, retry heavy if it looks JS-shaped.
        light_result = await self._fetch_light(params)
        if _should_retry_heavy(light_result.html or "", light_result.status_code):
            logger.info(
                "web_crawl_auto_retry_heavy",
                url=params.url,
                status_code=light_result.status_code,
            )
            heavy_result = await self._fetch_heavy(params)
            return self._apply_extract_filter(heavy_result, params.extract)

        return self._apply_extract_filter(light_result, params.extract)

    # ── Mode implementations ─────────────────────────────────────────────

    async def _fetch_light(self, params: WebCrawlInput) -> WebCrawlOutput:
        ua = _random_user_agent()
        headers = {"User-Agent": ua}

        started = time.perf_counter()
        async with httpx.AsyncClient(
            timeout=params.timeout_seconds,
            follow_redirects=True,
            headers=headers,
        ) as client:
            response = await client.get(params.url)
        fetch_time_ms = int((time.perf_counter() - started) * 1000)

        raw_html = response.text
        extracted = _extract_content(raw_html)

        return WebCrawlOutput(
            url=str(response.url),
            status_code=response.status_code,
            mode_used="light",
            text=extracted["text"],
            html=raw_html,
            title=extracted["title"],
            meta_tags=extracted["meta_tags"],
            script_sources=extracted["script_sources"],
            headers={k: v for k, v in response.headers.items()},
            cookies={},  # not populated in light mode (single-shot GET)
            fetch_time_ms=fetch_time_ms,
        )

    async def _fetch_heavy(self, params: WebCrawlInput) -> WebCrawlOutput:
        # Lazy import — keeps module load cheap and produces a clean
        # ImportError (caught by the base class) when Playwright is absent.
        from playwright.async_api import async_playwright

        ua = _random_user_agent()
        timeout_ms = params.timeout_seconds * 1000

        started = time.perf_counter()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            context = await browser.new_context(user_agent=ua)
            try:
                page = await context.new_page()
                response = await page.goto(
                    params.url,
                    timeout=timeout_ms,
                    wait_until="domcontentloaded",
                )
                raw_html = await page.content()
                title = await page.title()
                cookies_list = await context.cookies()
                final_url = page.url
                status_code = response.status if response is not None else 0
                response_headers: dict[str, str] = (
                    dict(await response.all_headers())
                    if response is not None
                    else {}
                )
            finally:
                # Always tear down — leaked Chromium processes are a
                # production nightmare. This runs even if goto() raises.
                await context.close()
                await browser.close()
        fetch_time_ms = int((time.perf_counter() - started) * 1000)

        extracted = _extract_content(raw_html)
        cookies = {c["name"]: c["value"] for c in cookies_list if "name" in c}

        return WebCrawlOutput(
            url=final_url,
            status_code=status_code,
            mode_used="heavy",
            text=extracted["text"],
            html=raw_html,
            title=title or extracted["title"],
            meta_tags=extracted["meta_tags"],
            script_sources=extracted["script_sources"],
            headers=response_headers,
            cookies=cookies,
            fetch_time_ms=fetch_time_ms,
        )

    # ── Output shaping ───────────────────────────────────────────────────

    @staticmethod
    def _apply_extract_filter(
        result: WebCrawlOutput, extract: Literal["text", "html", "both"]
    ) -> WebCrawlOutput:
        """Honour the `extract` input by zeroing the unrequested field.

        `title`, `meta_tags`, and `script_sources` are derived for free
        while parsing — no reason to suppress them.
        """
        if extract == "text":
            result.html = None
        elif extract == "html":
            result.text = None
        return result
