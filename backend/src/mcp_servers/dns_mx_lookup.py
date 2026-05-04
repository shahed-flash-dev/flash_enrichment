"""DNS/MX lookup MCP server.

Pure-code tool, no LLM, no external paid APIs — just the system DNS
resolver. Used by:

- Email Verifier (MX → SMTP host selection)
- Tech Stack Analyzer (MX/A/CNAME/NS → email & hosting provider hints)

All five record types are queried in parallel via `asyncio.gather` so the
total wall-clock equals the slowest single query (~100-200ms in
practice). Each query is independently fault-tolerant — a missing TXT
record never poisons the rest of the response.

Inference functions are pure module-level helpers (`_infer_*`) so they
can be unit-tested without standing up the MCP machinery.
"""
from __future__ import annotations

import asyncio
from typing import ClassVar, Literal, Optional

import dns.exception
import dns.resolver
import structlog
from pydantic import BaseModel, ConfigDict, Field

from src.mcp_servers.base_mcp_server import BaseMCPServer

logger = structlog.get_logger(__name__)


# ── Schemas ──────────────────────────────────────────────────────────────

RecordType = Literal["MX", "A", "CNAME", "NS", "TXT"]
_ALL_RECORD_TYPES: tuple[RecordType, ...] = ("MX", "A", "CNAME", "NS", "TXT")


class DNSMXInput(BaseModel):
    """Input for the dns_mx_lookup tool."""

    model_config = ConfigDict(from_attributes=True)

    domain: str = Field(..., min_length=1, max_length=255)
    record_types: list[RecordType] = Field(
        default_factory=lambda: list(_ALL_RECORD_TYPES),
        description="Which record types to query. Defaults to all five.",
    )


class MXRecord(BaseModel):
    """A single MX record. Sorted output is ascending by `priority`
    (lowest preference = try first per RFC 5321)."""

    model_config = ConfigDict(from_attributes=True)

    host: str
    priority: int


class DNSMXOutput(BaseModel):
    """Output of the dns_mx_lookup tool. Lists for unrequested record
    types stay empty so the schema shape is stable for callers."""

    model_config = ConfigDict(from_attributes=True)

    domain: str
    mx: list[MXRecord] = Field(default_factory=list)
    a: list[str] = Field(default_factory=list)
    cname: list[str] = Field(default_factory=list)
    ns: list[str] = Field(default_factory=list)
    txt: list[str] = Field(default_factory=list)
    inferred_email_provider: Optional[str] = None
    inferred_hosting: Optional[str] = None
    inferred_dns_provider: Optional[str] = None


# ── Provider-pattern tables ──────────────────────────────────────────────
# First match wins; order encodes specificity. Patterns are matched as
# substrings against lowercased, trailing-dot-stripped hostnames.

_EMAIL_PROVIDER_PATTERNS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("google.com", "googlemail.com"), "google_workspace"),
    (("outlook.com", "protection.outlook.com"), "microsoft_365"),
    (("zoho.com", "zoho.in", "zoho.eu"), "zoho"),
    (("pphosted.com", "proofpoint"), "proofpoint"),
    (("mimecast",), "mimecast"),
    (("yahoodns", "yahoo.com"), "yahoo"),
)

_HOSTING_CNAME_PATTERNS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("herokuapp.com",), "heroku"),
    (("netlify",), "netlify"),
    (("vercel",), "vercel"),
    (("github.io", "githubusercontent"), "github_pages"),
    (("wpengine",), "wpengine"),
    (("shopify",), "shopify"),
)

_DNS_PROVIDER_PATTERNS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("cloudflare",), "cloudflare"),
    (("awsdns",), "aws_route53"),
    (("domaincontrol",), "godaddy"),
    (("registrar-servers",), "namecheap"),
    (("googledomains", "google.com"), "google_domains"),
)


# ── Inference helpers (pure functions) ───────────────────────────────────


def _match_first(host: str, patterns: tuple[tuple[tuple[str, ...], str], ...]) -> Optional[str]:
    """Return the label for the first pattern tuple any of whose
    substrings appears in `host`. Caller passes already-lowercased host."""
    for needles, label in patterns:
        if any(n in host for n in needles):
            return label
    return None


def _infer_email_provider(mx_hosts: list[str]) -> Optional[str]:
    """Infer email provider from MX hostnames. None if no MX at all."""
    if not mx_hosts:
        return None
    for host in mx_hosts:
        match = _match_first(host, _EMAIL_PROVIDER_PATTERNS)
        if match:
            return match
    return "custom"


def _infer_hosting(
    cname_targets: list[str], a_ips: list[str], ns_hosts: list[str]
) -> Optional[str]:
    """Infer hosting platform.

    CNAME wins (most specific). Cloudflare-IP-range guessing is only
    accepted when NS *also* points to Cloudflare — the 104/8 range is
    shared with millions of CF-as-DNS-only sites hosted elsewhere.
    """
    if not cname_targets and not a_ips:
        return None

    for target in cname_targets:
        match = _match_first(target, _HOSTING_CNAME_PATTERNS)
        if match:
            return match

    # A-range hint requires NS confirmation to avoid false positives.
    ns_says_cloudflare = any("cloudflare" in n for n in ns_hosts)
    if ns_says_cloudflare and any(ip.startswith("104.") for ip in a_ips):
        return "cloudflare"

    return "custom"


def _infer_dns_provider(ns_hosts: list[str]) -> Optional[str]:
    """Infer DNS provider from NS hostnames. None if no NS at all."""
    if not ns_hosts:
        return None
    for host in ns_hosts:
        match = _match_first(host, _DNS_PROVIDER_PATTERNS)
        if match:
            return match
    return "custom"


# ── Per-record-type sync queries (run via asyncio.to_thread) ─────────────
#
# Each function catches the four expected "no record" exceptions and
# returns an empty result. These are not error conditions — a domain
# legitimately may have no TXT records, no MX, etc. Logged at debug so
# they're available for ops investigation but don't pollute prod logs.

_EXPECTED_EMPTY = (
    dns.resolver.NXDOMAIN,
    dns.resolver.NoAnswer,
    dns.resolver.NoNameservers,
    dns.exception.Timeout,
)


def _normalise_host(name: object) -> str:
    """Lowercase + strip trailing dot from a dnspython Name (or anything
    with a sensible __str__)."""
    return str(name).rstrip(".").lower()


def _query_mx(domain: str) -> list[MXRecord]:
    try:
        answer = dns.resolver.resolve(domain, "MX")
    except _EXPECTED_EMPTY as exc:
        logger.debug("dns_no_record", domain=domain, type="MX", reason=type(exc).__name__)
        return []
    records = [
        MXRecord(host=_normalise_host(r.exchange), priority=int(r.preference))
        for r in answer
    ]
    records.sort(key=lambda r: r.priority)
    return records


def _query_a(domain: str) -> list[str]:
    try:
        answer = dns.resolver.resolve(domain, "A")
    except _EXPECTED_EMPTY as exc:
        logger.debug("dns_no_record", domain=domain, type="A", reason=type(exc).__name__)
        return []
    return [str(r.address) for r in answer]


def _query_cname(domain: str) -> list[str]:
    try:
        answer = dns.resolver.resolve(domain, "CNAME")
    except _EXPECTED_EMPTY as exc:
        logger.debug("dns_no_record", domain=domain, type="CNAME", reason=type(exc).__name__)
        return []
    return [_normalise_host(r.target) for r in answer]


def _query_ns(domain: str) -> list[str]:
    try:
        answer = dns.resolver.resolve(domain, "NS")
    except _EXPECTED_EMPTY as exc:
        logger.debug("dns_no_record", domain=domain, type="NS", reason=type(exc).__name__)
        return []
    return [_normalise_host(r.target) for r in answer]


def _query_txt(domain: str) -> list[str]:
    try:
        answer = dns.resolver.resolve(domain, "TXT")
    except _EXPECTED_EMPTY as exc:
        logger.debug("dns_no_record", domain=domain, type="TXT", reason=type(exc).__name__)
        return []
    # TXT records can be chunked across multiple 255-byte segments;
    # join the chunks per-record before decoding.
    out: list[str] = []
    for r in answer:
        joined = b"".join(r.strings)
        out.append(joined.decode("utf-8", errors="replace"))
    return out


_QUERY_DISPATCH = {
    "MX": _query_mx,
    "A": _query_a,
    "CNAME": _query_cname,
    "NS": _query_ns,
    "TXT": _query_txt,
}


# ── MCP server ───────────────────────────────────────────────────────────


class DNSMXLookupMCPServer(BaseMCPServer):
    """The dns_mx_lookup tool. Free DNS queries plus light inference."""

    name: ClassVar[str] = "dns_mx_lookup"
    description: ClassVar[str] = (
        "Look up DNS records for a domain — MX, A, CNAME, NS, TXT. "
        "Infers email provider and hosting platform from the results."
    )
    input_schema: ClassVar[type[BaseModel]] = DNSMXInput
    output_schema: ClassVar[type[BaseModel]] = DNSMXOutput

    async def _execute(self, params: DNSMXInput) -> DNSMXOutput:  # type: ignore[override]
        domain = params.domain.strip().rstrip(".").lower()

        # Deduplicate while preserving the canonical order — protects
        # against callers passing ["MX", "MX", "A"].
        requested = [t for t in _ALL_RECORD_TYPES if t in set(params.record_types)]

        # Fan out: one to_thread coroutine per requested record type.
        tasks = [
            asyncio.to_thread(_QUERY_DISPATCH[rtype], domain) for rtype in requested
        ]
        gathered = await asyncio.gather(*tasks, return_exceptions=True)

        # Collect into typed buckets. Anything unexpected → log a
        # warning and treat as empty for that type.
        mx: list[MXRecord] = []
        a: list[str] = []
        cname: list[str] = []
        ns: list[str] = []
        txt: list[str] = []

        for rtype, result in zip(requested, gathered):
            if isinstance(result, BaseException):
                logger.warning(
                    "dns_unexpected_error",
                    domain=domain,
                    type=rtype,
                    error_type=type(result).__name__,
                    error=str(result),
                )
                continue
            if rtype == "MX":
                mx = result  # type: ignore[assignment]
            elif rtype == "A":
                a = result  # type: ignore[assignment]
            elif rtype == "CNAME":
                cname = result  # type: ignore[assignment]
            elif rtype == "NS":
                ns = result  # type: ignore[assignment]
            elif rtype == "TXT":
                txt = result  # type: ignore[assignment]

        return DNSMXOutput(
            domain=domain,
            mx=mx,
            a=a,
            cname=cname,
            ns=ns,
            txt=txt,
            inferred_email_provider=_infer_email_provider([r.host for r in mx]),
            inferred_hosting=_infer_hosting(cname, a, ns),
            inferred_dns_provider=_infer_dns_provider(ns),
        )


__all__ = [
    "DNSMXInput",
    "DNSMXLookupMCPServer",
    "DNSMXOutput",
    "MXRecord",
    "_infer_dns_provider",
    "_infer_email_provider",
    "_infer_hosting",
    "_query_a",
    "_query_cname",
    "_query_mx",
    "_query_ns",
    "_query_txt",
]
