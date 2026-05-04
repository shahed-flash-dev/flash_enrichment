"""Tests for the DNS/MX lookup MCP server.

`dns.resolver.resolve` is patched at the module the server imports it
from, so no real DNS queries hit the network. Fake rdata objects mimic
just the attributes dnspython actually exposes (`exchange`/`preference`
for MX, `address` for A, `target` for CNAME/NS, `strings` for TXT).
"""
from __future__ import annotations

from typing import Iterable
from unittest.mock import MagicMock

import dns.exception
import dns.resolver
import pytest

from src.mcp_servers.dns_mx_lookup import (
    DNSMXLookupMCPServer,
    _infer_dns_provider,
    _infer_email_provider,
    _infer_hosting,
)


# ── Fake rdata helpers ───────────────────────────────────────────────────


class _FakeName:
    """Mimics a dns.name.Name — only `__str__` matters for normalisation."""

    def __init__(self, text: str) -> None:
        self._text = text

    def __str__(self) -> str:  # dnspython names render with trailing dot
        return self._text


class _FakeMX:
    def __init__(self, host: str, priority: int) -> None:
        self.exchange = _FakeName(host)
        self.preference = priority


class _FakeA:
    def __init__(self, ip: str) -> None:
        self.address = ip


class _FakeTarget:
    def __init__(self, host: str) -> None:
        self.target = _FakeName(host)


class _FakeTXT:
    def __init__(self, *chunks: bytes) -> None:
        self.strings = list(chunks)


def _patch_resolver(mocker, **per_type) -> MagicMock:
    """Patch `dns.resolver.resolve` with a side_effect that dispatches
    on the second positional argument (the rdtype string).

    `per_type` values may be either:
      - an iterable of fake rdata objects (returned), or
      - an exception class (raised), or
      - an exception instance (raised).
    """

    def _side_effect(qname: str, rdtype: str, *args, **kwargs):
        if rdtype not in per_type:
            raise dns.resolver.NoAnswer()
        value = per_type[rdtype]
        if isinstance(value, type) and issubclass(value, BaseException):
            raise value()
        if isinstance(value, BaseException):
            raise value
        return list(value)

    return mocker.patch(
        "src.mcp_servers.dns_mx_lookup.dns.resolver.resolve",
        side_effect=_side_effect,
    )


# ── End-to-end tests via DNSMXLookupMCPServer.execute ────────────────────


@pytest.mark.asyncio
async def test_full_lookup_populates_every_field(mocker) -> None:
    """All five record types return data — every output bucket fills."""
    _patch_resolver(
        mocker,
        MX=[
            _FakeMX("mx2.acme.io.", 20),
            _FakeMX("mx1.acme.io.", 10),  # out of order on purpose
        ],
        A=[_FakeA("203.0.113.5")],
        CNAME=[_FakeTarget("edge.acme.io.")],
        NS=[_FakeTarget("ns1.acme.io."), _FakeTarget("ns2.acme.io.")],
        TXT=[_FakeTXT(b"v=spf1 -all")],
    )

    response = await DNSMXLookupMCPServer().execute({"domain": "Acme.IO"})

    assert response.status == "success"
    data = response.data
    assert data is not None
    assert data["domain"] == "acme.io"
    # MX sorted ascending by priority + lowercased + trailing dot stripped
    assert data["mx"] == [
        {"host": "mx1.acme.io", "priority": 10},
        {"host": "mx2.acme.io", "priority": 20},
    ]
    assert data["a"] == ["203.0.113.5"]
    assert data["cname"] == ["edge.acme.io"]
    assert data["ns"] == ["ns1.acme.io", "ns2.acme.io"]
    assert data["txt"] == ["v=spf1 -all"]


@pytest.mark.asyncio
async def test_mx_google_workspace_inference(mocker) -> None:
    _patch_resolver(mocker, MX=[_FakeMX("aspmx.l.google.com.", 1)])
    response = await DNSMXLookupMCPServer().execute(
        {"domain": "x.example", "record_types": ["MX"]}
    )
    assert response.data is not None
    assert response.data["inferred_email_provider"] == "google_workspace"


@pytest.mark.asyncio
async def test_mx_microsoft_365_inference(mocker) -> None:
    _patch_resolver(
        mocker, MX=[_FakeMX("acme-com.mail.protection.outlook.com.", 0)]
    )
    response = await DNSMXLookupMCPServer().execute(
        {"domain": "x.example", "record_types": ["MX"]}
    )
    assert response.data is not None
    assert response.data["inferred_email_provider"] == "microsoft_365"


@pytest.mark.asyncio
async def test_mx_zoho_inference(mocker) -> None:
    _patch_resolver(mocker, MX=[_FakeMX("mx.zoho.com.", 10)])
    response = await DNSMXLookupMCPServer().execute(
        {"domain": "x.example", "record_types": ["MX"]}
    )
    assert response.data is not None
    assert response.data["inferred_email_provider"] == "zoho"


@pytest.mark.asyncio
async def test_no_mx_records_means_email_provider_is_none(mocker) -> None:
    _patch_resolver(mocker, MX=dns.resolver.NXDOMAIN)
    response = await DNSMXLookupMCPServer().execute(
        {"domain": "x.example", "record_types": ["MX"]}
    )
    assert response.status == "success"  # no MX is not an error
    assert response.data is not None
    assert response.data["mx"] == []
    assert response.data["inferred_email_provider"] is None


@pytest.mark.asyncio
async def test_cname_vercel_inference(mocker) -> None:
    _patch_resolver(mocker, CNAME=[_FakeTarget("cname.vercel-dns.com.")])
    response = await DNSMXLookupMCPServer().execute(
        {"domain": "x.example", "record_types": ["CNAME"]}
    )
    assert response.data is not None
    assert response.data["inferred_hosting"] == "vercel"


@pytest.mark.asyncio
async def test_ns_cloudflare_inference(mocker) -> None:
    _patch_resolver(
        mocker,
        NS=[_FakeTarget("ns1.cloudflare.com."), _FakeTarget("ns2.cloudflare.com.")],
    )
    response = await DNSMXLookupMCPServer().execute(
        {"domain": "x.example", "record_types": ["NS"]}
    )
    assert response.data is not None
    assert response.data["inferred_dns_provider"] == "cloudflare"


@pytest.mark.asyncio
async def test_partial_failure_one_type_missing(mocker) -> None:
    """MX returns data, TXT raises NXDOMAIN — MX still populated."""
    _patch_resolver(
        mocker,
        MX=[_FakeMX("mx1.acme.io.", 10)],
        TXT=dns.resolver.NXDOMAIN,
    )
    response = await DNSMXLookupMCPServer().execute(
        {"domain": "acme.io", "record_types": ["MX", "TXT"]}
    )
    assert response.status == "success"
    assert response.data is not None
    assert response.data["mx"] == [{"host": "mx1.acme.io", "priority": 10}]
    assert response.data["txt"] == []


@pytest.mark.asyncio
async def test_complete_failure_returns_success_with_empty_buckets(mocker) -> None:
    """All five queries raise NXDOMAIN — response is success, all empty."""
    _patch_resolver(
        mocker,
        MX=dns.resolver.NXDOMAIN,
        A=dns.resolver.NXDOMAIN,
        CNAME=dns.resolver.NXDOMAIN,
        NS=dns.resolver.NXDOMAIN,
        TXT=dns.resolver.NXDOMAIN,
    )
    response = await DNSMXLookupMCPServer().execute(
        {"domain": "no-such-domain.invalid"}
    )
    assert response.status == "success"
    data = response.data
    assert data is not None
    assert data["mx"] == []
    assert data["a"] == []
    assert data["cname"] == []
    assert data["ns"] == []
    assert data["txt"] == []
    assert data["inferred_email_provider"] is None
    assert data["inferred_hosting"] is None
    assert data["inferred_dns_provider"] is None


@pytest.mark.asyncio
async def test_selective_record_types_only_queries_requested(mocker) -> None:
    """`record_types=['MX', 'A']` — resolver invoked only for those two."""
    resolve_mock = _patch_resolver(
        mocker,
        MX=[_FakeMX("mx.acme.io.", 10)],
        A=[_FakeA("203.0.113.5")],
    )
    response = await DNSMXLookupMCPServer().execute(
        {"domain": "acme.io", "record_types": ["MX", "A"]}
    )

    assert response.status == "success"
    assert response.data is not None
    assert response.data["cname"] == []
    assert response.data["ns"] == []
    assert response.data["txt"] == []

    # Resolver called exactly twice, with MX and A only.
    assert resolve_mock.call_count == 2
    queried_types = {c.args[1] for c in resolve_mock.call_args_list}
    assert queried_types == {"MX", "A"}


@pytest.mark.asyncio
async def test_empty_domain_is_rejected_by_input_validation() -> None:
    response = await DNSMXLookupMCPServer().execute({"domain": ""})
    assert response.status == "error"
    assert "invalid input" in (response.error_message or "")


# ── Pure-function inference tests (bonus coverage of the cloudflare
# cross-check rule the brief calls out explicitly) ───────────────────────


def test_infer_hosting_requires_ns_to_confirm_cloudflare() -> None:
    """A 104.x IP alone is not cloudflare — needs NS confirmation."""
    # No NS hint → custom (NOT cloudflare).
    assert _infer_hosting([], ["104.21.0.5"], []) == "custom"
    # NS confirms → cloudflare.
    assert (
        _infer_hosting([], ["104.21.0.5"], ["ns1.cloudflare.com"]) == "cloudflare"
    )
    # NS-only cloudflare without A in 104/8 → not labelled as hosting.
    # (DNS provider is inferred separately by _infer_dns_provider.)
    assert _infer_hosting([], ["52.1.2.3"], ["ns1.cloudflare.com"]) == "custom"


def test_infer_email_returns_custom_when_mx_present_but_unrecognised() -> None:
    assert _infer_email_provider(["mail.acme-internal.io"]) == "custom"


def test_infer_dns_provider_matches_known_patterns() -> None:
    assert _infer_dns_provider(["ns1.awsdns-12.org"]) == "aws_route53"
    assert _infer_dns_provider(["ns01.domaincontrol.com"]) == "godaddy"
    assert _infer_dns_provider([]) is None
