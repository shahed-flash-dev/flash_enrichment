"""Tests for the Web Crawler MCP server.

All network and browser interactions are mocked. respx covers httpx calls
for light mode; pytest-mock fakes the Playwright object graph for heavy
mode. No test launches a real browser or makes a real HTTP request.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx

from src.mcp_servers.web_crawler import (
    _USER_AGENTS,
    WebCrawlerMCPServer,
    _extract_content,
    _extract_meta_tags,
    _should_retry_heavy,
)


# ── Helpers ───────────────────────────────────────────────────────────────


_FULL_PAGE_HTML = (
    "<!doctype html><html><head>"
    "<title>Acme Corp — B2B SaaS</title>"
    "<meta name=\"description\" content=\"We build great B2B software.\">"
    "<meta name=\"keywords\" content=\"saas, b2b\">"
    "<meta property=\"og:title\" content=\"Acme Corp\">"
    "<meta content=\"@acmecorp\" name=\"twitter:site\">"  # reversed-order
    "<script src=\"https://cdn.example.com/main.js\"></script>"
    "<script src=\"/static/app.js\"></script>"
    "</head><body>"
    "<nav>Home About Pricing Contact</nav>"
    "<header>Acme Corp navigation header content here</header>"
    "<main><h1>Welcome to Acme</h1>"
    "<p>" + ("We help teams ship faster. " * 80) + "</p></main>"
    "<footer>(c) 2026 Acme Corp — All rights reserved.</footer>"
    "<script>window.__INIT__ = true;</script>"
    "</body></html>"
)

_SPA_SHELL_HTML = (
    "<!doctype html><html><head><title>Loading…</title></head>"
    "<body><div id=\"root\"></div></body></html>"
)


def _make_playwright_mock(
    mocker,
    *,
    rendered_html: str,
    title: str,
    final_url: str,
    status: int,
    cookies: list[dict] | None = None,
    response_headers: dict[str, str] | None = None,
) -> dict:
    """Build a mock chain mirroring the playwright async API.

    Returns a dict of the inner mocks so individual tests can assert on
    them (e.g. context.close() was called).
    """
    response = MagicMock()
    response.status = status
    response.url = final_url
    response.all_headers = AsyncMock(return_value=response_headers or {})

    page = MagicMock()
    page.goto = AsyncMock(return_value=response)
    page.content = AsyncMock(return_value=rendered_html)
    page.title = AsyncMock(return_value=title)
    page.url = final_url

    context = MagicMock()
    context.new_page = AsyncMock(return_value=page)
    context.cookies = AsyncMock(return_value=cookies or [])
    context.close = AsyncMock()

    browser = MagicMock()
    browser.new_context = AsyncMock(return_value=context)
    browser.close = AsyncMock()

    chromium = MagicMock()
    chromium.launch = AsyncMock(return_value=browser)

    pw = MagicMock()
    pw.chromium = chromium

    pw_cm = MagicMock()
    pw_cm.__aenter__ = AsyncMock(return_value=pw)
    pw_cm.__aexit__ = AsyncMock(return_value=None)

    mocker.patch(
        "playwright.async_api.async_playwright",
        return_value=pw_cm,
    )

    return {
        "playwright": pw,
        "browser": browser,
        "context": context,
        "page": page,
        "response": response,
    }


# ── Light mode ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@respx.mock
async def test_light_mode_returns_full_page_output() -> None:
    """Happy path: a 200 with a real HTML body produces a populated output."""
    respx.get("https://acmecorp.com/").mock(
        return_value=httpx.Response(
            200,
            html=_FULL_PAGE_HTML,
            headers={"content-type": "text/html"},
        )
    )

    response = await WebCrawlerMCPServer().execute(
        {"url": "https://acmecorp.com/", "mode": "light"}
    )

    assert response.status == "success"
    data = response.data
    assert data is not None
    assert data["mode_used"] == "light"
    assert data["status_code"] == 200
    assert data["title"] == "Acme Corp — B2B SaaS"
    assert data["meta_tags"]["description"] == "We build great B2B software."
    assert data["meta_tags"]["og:title"] == "Acme Corp"
    assert "ship faster" in (data["text"] or "")
    assert data["html"] is not None
    assert data["headers"].get("content-type", "").startswith("text/html")
    assert data["cookies"] == {}
    assert data["fetch_time_ms"] >= 0


@pytest.mark.asyncio
@respx.mock
async def test_light_mode_extracts_all_script_sources() -> None:
    """Every <script src=> is captured, in document order."""
    respx.get("https://acmecorp.com/").mock(
        return_value=httpx.Response(200, html=_FULL_PAGE_HTML)
    )

    response = await WebCrawlerMCPServer().execute(
        {"url": "https://acmecorp.com/", "mode": "light"}
    )

    assert response.status == "success"
    sources = response.data["script_sources"]
    assert sources == [
        "https://cdn.example.com/main.js",
        "/static/app.js",
    ]


@pytest.mark.asyncio
@respx.mock
async def test_light_mode_timeout_returns_error_response() -> None:
    """An httpx TimeoutException becomes status='error' on the wrapper."""
    respx.get("https://acmecorp.com/").mock(
        side_effect=httpx.TimeoutException("simulated timeout")
    )

    response = await WebCrawlerMCPServer().execute(
        {"url": "https://acmecorp.com/", "mode": "light", "timeout_seconds": 1}
    )

    assert response.status == "error"
    assert "TimeoutException" in (response.error_message or "")
    assert response.duration_ms is not None


# ── Auto mode ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@respx.mock
async def test_auto_mode_retries_heavy_for_spa_shell(mocker) -> None:
    """A near-empty SPA shell triggers a heavy retry; mode_used='heavy'."""
    respx.get("https://spa.example.com/").mock(
        return_value=httpx.Response(200, html=_SPA_SHELL_HTML)
    )
    mocks = _make_playwright_mock(
        mocker,
        rendered_html=_FULL_PAGE_HTML,
        title="Acme Corp — B2B SaaS",
        final_url="https://spa.example.com/",
        status=200,
    )

    response = await WebCrawlerMCPServer().execute(
        {"url": "https://spa.example.com/", "mode": "auto"}
    )

    assert response.status == "success"
    assert response.data["mode_used"] == "heavy"
    assert "ship faster" in response.data["text"]
    # Browser teardown ran exactly once each.
    mocks["context"].close.assert_awaited_once()
    mocks["browser"].close.assert_awaited_once()


@pytest.mark.asyncio
@respx.mock
async def test_auto_mode_keeps_light_when_page_is_full(mocker) -> None:
    """A fully-rendered light response sticks with light — no heavy call."""
    respx.get("https://acmecorp.com/").mock(
        return_value=httpx.Response(200, html=_FULL_PAGE_HTML)
    )
    spy = mocker.patch("playwright.async_api.async_playwright")

    response = await WebCrawlerMCPServer().execute(
        {"url": "https://acmecorp.com/", "mode": "auto"}
    )

    assert response.status == "success"
    assert response.data["mode_used"] == "light"
    spy.assert_not_called()


# ── Heavy mode ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_heavy_mode_returns_rendered_content(mocker) -> None:
    """Heavy mode plumbs Playwright output into the schema, cookies and all."""
    cookies = [
        {"name": "session", "value": "abc123"},
        {"name": "consent", "value": "ok"},
    ]
    mocks = _make_playwright_mock(
        mocker,
        rendered_html=_FULL_PAGE_HTML,
        title="Acme Corp — B2B SaaS",
        final_url="https://acmecorp.com/",
        status=200,
        cookies=cookies,
        response_headers={"content-type": "text/html; charset=utf-8"},
    )

    response = await WebCrawlerMCPServer().execute(
        {"url": "https://acmecorp.com/", "mode": "heavy"}
    )

    assert response.status == "success"
    data = response.data
    assert data["mode_used"] == "heavy"
    assert data["status_code"] == 200
    assert data["title"] == "Acme Corp — B2B SaaS"
    assert data["cookies"] == {"session": "abc123", "consent": "ok"}
    assert data["headers"]["content-type"].startswith("text/html")
    # Heavy mode must use a UA from our list (consistent fingerprint).
    launch_kwargs = mocks["browser"].new_context.await_args.kwargs
    assert launch_kwargs["user_agent"] in _USER_AGENTS
    # Cleanup ran.
    mocks["context"].close.assert_awaited_once()
    mocks["browser"].close.assert_awaited_once()


# ── Helper / extraction ───────────────────────────────────────────────────


def test_extract_content_pulls_title_meta_scripts_text() -> None:
    """One end-to-end check that all four extraction paths fire correctly."""
    extracted = _extract_content(_FULL_PAGE_HTML)

    assert extracted["title"] == "Acme Corp — B2B SaaS"
    assert "description" in extracted["meta_tags"]
    assert "og:title" in extracted["meta_tags"]
    assert "twitter:site" in extracted["meta_tags"]  # reversed-order survived
    assert extracted["script_sources"] == [
        "https://cdn.example.com/main.js",
        "/static/app.js",
    ]
    assert "ship faster" in extracted["text"]


def test_extract_content_strips_nav_footer_script_blocks() -> None:
    """Text output omits content from <nav>, <footer>, <header>, <script>."""
    extracted = _extract_content(_FULL_PAGE_HTML)
    text = extracted["text"]

    # Phrases that appear ONLY inside stripped tags must not survive.
    assert "Home About Pricing Contact" not in text  # <nav>
    assert "(c) 2026 Acme Corp" not in text  # <footer>
    assert "navigation header content" not in text  # <header>
    assert "window.__INIT__" not in text  # <script>
    # Phrases that appear in <main> must survive.
    assert "Welcome to Acme" in text


@pytest.mark.parametrize(
    "raw_html,status_code,expected",
    [
        # Suspiciously empty body → retry.
        ("<html><body></body></html>", 200, True),
        # "Enable JavaScript" message → retry.
        (
            "<html><body><p>Please enable JavaScript to continue. "
            + ("filler " * 200)
            + "</p></body></html>",
            200,
            True,
        ),
        # Substantial <noscript> fallback → retry.
        (
            "<html><body>"
            + ("ok " * 200)
            + "<noscript>"
            + ("This site requires a script-enabled browser to display "
               "company information correctly. " * 3)
            + "</noscript></body></html>",
            200,
            True,
        ),
        # Full page with plenty of text → no retry.
        (_FULL_PAGE_HTML, 200, False),
        # Non-200 → never retry.
        ("<html><body></body></html>", 500, False),
    ],
)
def test_should_retry_heavy_decisions(
    raw_html: str, status_code: int, expected: bool
) -> None:
    """Auto-detect decision table: cover every branch in one parametrised test."""
    assert _should_retry_heavy(raw_html, status_code) is expected


def test_extract_meta_tags_supports_open_graph() -> None:
    """OG (`property=`) tags are captured alongside `name=` tags."""
    html = (
        '<meta property="og:type" content="website">'
        '<meta property="og:image" content="https://example.com/img.png">'
    )

    tags = _extract_meta_tags(html)

    assert tags["og:type"] == "website"
    assert tags["og:image"] == "https://example.com/img.png"


# ── Behaviour: UA + extract ───────────────────────────────────────────────


@pytest.mark.asyncio
@respx.mock
async def test_light_mode_uses_user_agent_from_pool() -> None:
    """Every light-mode request carries a UA from `_USER_AGENTS`."""
    route = respx.get("https://acmecorp.com/").mock(
        return_value=httpx.Response(200, html=_FULL_PAGE_HTML)
    )

    await WebCrawlerMCPServer().execute(
        {"url": "https://acmecorp.com/", "mode": "light"}
    )

    sent_ua = route.calls.last.request.headers.get("user-agent")
    assert sent_ua is not None
    assert sent_ua in _USER_AGENTS


@pytest.mark.asyncio
@respx.mock
async def test_extract_text_only_returns_text_no_html() -> None:
    """`extract='text'` populates `text`, leaves `html` as None."""
    respx.get("https://acmecorp.com/").mock(
        return_value=httpx.Response(200, html=_FULL_PAGE_HTML)
    )

    response = await WebCrawlerMCPServer().execute(
        {"url": "https://acmecorp.com/", "mode": "light", "extract": "text"}
    )

    assert response.status == "success"
    assert response.data["text"] is not None
    assert response.data["html"] is None


@pytest.mark.asyncio
@respx.mock
async def test_extract_html_only_returns_html_no_text() -> None:
    """`extract='html'` populates `html`, leaves `text` as None."""
    respx.get("https://acmecorp.com/").mock(
        return_value=httpx.Response(200, html=_FULL_PAGE_HTML)
    )

    response = await WebCrawlerMCPServer().execute(
        {"url": "https://acmecorp.com/", "mode": "light", "extract": "html"}
    )

    assert response.status == "success"
    assert response.data["html"] is not None
    assert response.data["text"] is None


@pytest.mark.asyncio
@respx.mock
async def test_extract_both_returns_both_fields() -> None:
    """`extract='both'` (default) populates both `text` and `html`."""
    respx.get("https://acmecorp.com/").mock(
        return_value=httpx.Response(200, html=_FULL_PAGE_HTML)
    )

    response = await WebCrawlerMCPServer().execute(
        {"url": "https://acmecorp.com/", "mode": "light"}
    )

    assert response.status == "success"
    assert response.data["text"] is not None
    assert response.data["html"] is not None
