"""Tests for the tech_signatures MCP server.

These tests run against the real signature catalogue shipped at
`src/data/tech_signatures.json` — the matcher is a pure function with
no I/O, so there's nothing to mock. A drift in the catalogue's
HubSpot/Stripe/etc. confidence values would surface here as test
failures, which is the right behavior: those values are part of the
public contract callers depend on.
"""
from __future__ import annotations

import pytest

from src.mcp_servers.tech_signatures import (
    SIGNATURE_DB,
    TechDefinition,
    TechSignaturesMCPServer,
    _load_signatures,
)


def _server() -> TechSignaturesMCPServer:
    return TechSignaturesMCPServer()


def _by_name(techs: list[dict], name: str) -> dict | None:
    return next((t for t in techs if t["name"] == name), None)


# ── Per-signature-type detection ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_hubspot_detected_via_script_source() -> None:
    response = await _server().execute(
        {"script_sources": ["https://js.hs-scripts.com/12345.js"]}
    )

    assert response.status == "success"
    assert response.data is not None
    hub = _by_name(response.data["technologies"], "HubSpot")
    assert hub is not None
    assert hub["category"] == "CRM"
    assert hub["confidence"] == 95
    assert any("hs-scripts" in m for m in hub["detection_methods"])


@pytest.mark.asyncio
async def test_cloudflare_detected_via_header() -> None:
    response = await _server().execute({"headers": {"cf-ray": "abc123-LHR"}})

    assert response.data is not None
    cf = _by_name(response.data["technologies"], "Cloudflare")
    assert cf is not None
    assert cf["category"] == "CDN & Performance"
    assert any("cf-ray" in m for m in cf["detection_methods"])


@pytest.mark.asyncio
async def test_ga4_detected_via_html_gtag_call() -> None:
    response = await _server().execute(
        {"html": "<script>gtag('config', 'G-ABC123');</script>"}
    )

    assert response.data is not None
    ga = _by_name(response.data["technologies"], "Google Analytics 4")
    assert ga is not None
    assert ga["category"] == "Analytics"


@pytest.mark.asyncio
async def test_meta_pixel_detected_via_script() -> None:
    response = await _server().execute(
        {"script_sources": ["https://connect.facebook.net/en_US/fbevents.js"]}
    )

    assert response.data is not None
    pixel = _by_name(response.data["technologies"], "Meta Pixel")
    assert pixel is not None
    assert pixel["category"] == "Advertising"


@pytest.mark.asyncio
async def test_stripe_detected_via_script() -> None:
    response = await _server().execute(
        {"script_sources": ["https://js.stripe.com/v3/"]}
    )

    assert response.data is not None
    stripe = _by_name(response.data["technologies"], "Stripe")
    assert stripe is not None
    assert stripe["category"] == "Payment"
    assert stripe["confidence"] == 95


@pytest.mark.asyncio
async def test_wordpress_detected_via_html_wp_content_path() -> None:
    response = await _server().execute(
        {"html": "<link rel='stylesheet' href='/wp-content/themes/main.css'>"}
    )

    assert response.data is not None
    wp = _by_name(response.data["technologies"], "WordPress")
    assert wp is not None
    assert wp["category"] == "CMS"


# ── Multi-technology + sorting + boost ──────────────────────────────────


@pytest.mark.asyncio
async def test_multiple_technologies_detected_in_one_call() -> None:
    response = await _server().execute(
        {
            "script_sources": [
                "https://js.hs-scripts.com/123.js",
                "https://www.googletagmanager.com/gtag/js?id=G-ABC",
            ]
        }
    )

    assert response.data is not None
    names = {t["name"] for t in response.data["technologies"]}
    assert {"HubSpot", "Google Analytics 4"}.issubset(names)
    assert response.data["total_detected"] >= 2


@pytest.mark.asyncio
async def test_multi_signature_match_boosts_confidence_capped_at_99() -> None:
    """HubSpot detected via script (95) AND cookie (80) → max + 5 capped 99."""
    response = await _server().execute(
        {
            "script_sources": ["https://js.hs-scripts.com/123.js"],
            "cookies": {"__hssc": "1.1.1700000000000"},
        }
    )

    assert response.data is not None
    hub = _by_name(response.data["technologies"], "HubSpot")
    assert hub is not None
    assert hub["confidence"] == 99  # min(99, 95 + 5)
    # Both detection methods recorded
    assert any("script:" in m for m in hub["detection_methods"])
    assert any("cookie:" in m for m in hub["detection_methods"])


@pytest.mark.asyncio
async def test_no_matches_returns_empty_list() -> None:
    response = await _server().execute(
        {"html": "<html><body>nothing of interest here</body></html>"}
    )

    assert response.status == "success"
    assert response.data is not None
    assert response.data["technologies"] == []
    assert response.data["total_detected"] == 0


@pytest.mark.asyncio
async def test_dns_based_detection_for_google_workspace() -> None:
    response = await _server().execute(
        {"dns_mx_hosts": ["aspmx.l.google.com", "alt1.aspmx.l.google.com"]}
    )

    assert response.data is not None
    gw = _by_name(response.data["technologies"], "Google Workspace")
    assert gw is not None
    assert gw["category"] == "Email Provider"
    assert any(m.startswith("dns_mx:") for m in gw["detection_methods"])


# ── Catalogue health ────────────────────────────────────────────────────


def test_signature_database_loads_and_has_at_least_75_entries() -> None:
    # SIGNATURE_DB was populated at import time — re-loading just exercises
    # the same parser/validation path on demand.
    techs = _load_signatures()

    assert len(SIGNATURE_DB) == len(techs)
    assert len(techs) >= 75

    # Every entry parses as a TechDefinition (already true by construction,
    # but a load-time failure would surface here for diagnostics).
    assert all(isinstance(t, TechDefinition) for t in techs)

    # No duplicate tech names — _load_signatures enforces this, but pin
    # the invariant in case the loader changes.
    names = [t.tech_name for t in techs]
    assert len(names) == len(set(names))


@pytest.mark.asyncio
async def test_results_are_sorted_by_confidence_descending() -> None:
    """Three techs with three distinct confidences come out in order."""
    response = await _server().execute(
        {
            # HubSpot via script (95) + cookie (80) → boosted to 99
            "script_sources": [
                "https://js.hs-scripts.com/123.js",
                "https://js.stripe.com/v3/",  # Stripe single sig → 95
            ],
            "cookies": {"__hssc": "x"},  # second HubSpot signal
            "html": "<script>gtag('config', 'G-X');</script>",  # GA4 html (85)
        }
    )

    assert response.data is not None
    techs = response.data["technologies"]
    confidences = [t["confidence"] for t in techs]
    assert confidences == sorted(confidences, reverse=True)

    # And the specific ordering for the three tools we explicitly triggered.
    triggered_order = [
        t["name"] for t in techs if t["name"] in
        {"HubSpot", "Stripe", "Google Analytics 4"}
    ]
    assert triggered_order == ["HubSpot", "Stripe", "Google Analytics 4"]
