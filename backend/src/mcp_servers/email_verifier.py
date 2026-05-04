"""Email verification MCP server.

A single-call tool: the Email Agent supplies a name + company domain,
and gets back a verification report. Internally the server:

1. Parses the name and generates candidate addresses (or accepts an
   explicit `custom_candidates` list and skips generation).
2. Looks up the domain's MX records via the `dns_mx_lookup` MCP server
   (cross-MCP call through the registry — same pattern as DDG search
   calling db_cache).
3. Probes the top-priority MX with a UUID-randomised fake recipient to
   detect catch-all domains (where every RCPT TO returns 250 and
   per-address verification is meaningless).
4. If not catch-all, opens a *separate* SMTP connection and sends RCPT
   TO for each candidate, recording the response code per address.
5. Ranks candidates and returns the best.

Every SMTP read/write is wrapped in `asyncio.wait_for` so a hanging
mailserver can't poison the enrichment job. Multi-line SMTP responses
(EHLO replies look like `250-FOO\\r\\n250-BAR\\r\\n250 BAZ`) are read
correctly per RFC 5321 — we loop until a line whose 4th character is a
space, not a dash.

`_VERIFY_SENDER` and `_HELO_DOMAIN` are module-level constants. Promote
to `settings` in a follow-up sweep — left here for this task because
`config.py` is off-limits in the current sprint scope.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from typing import ClassVar, Literal, Optional

import structlog
from pydantic import BaseModel, ConfigDict, Field

from src.mcp_servers.base_mcp_server import BaseMCPServer

logger = structlog.get_logger(__name__)


# ── Tunables ────────────────────────────────────────────────────────────
# TODO(post-sprint-3): promote to src/config.py settings.
_VERIFY_SENDER = "verify@flash-enrichment.com"
_HELO_DOMAIN = "flash-enrichment.com"
_SMTP_TIMEOUT_SECONDS = 5.0
_SMTP_CONNECT_TIMEOUT_SECONDS = 10.0
_SMTP_PORT = 25

# Confidence values per the spec — single source of truth.
_CONF_VERIFIED = 88
_CONF_VERIFIED_BUT_CATCH_ALL = 55
_CONF_CATCH_ALL_ONLY = 50
_CONF_UNVERIFIABLE = 35
_CONF_NO_MX = 0


# ── Schemas ──────────────────────────────────────────────────────────────


class EmailVerifyInput(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str = Field(..., min_length=1, max_length=200)
    domain: str = Field(..., min_length=1, max_length=255)
    custom_candidates: list[str] = Field(default_factory=list)


CandidateStatus = Literal["valid", "invalid", "catch_all", "unknown"]
VerificationStatus = Literal[
    "verified", "catch_all", "unverifiable", "no_mx", "all_rejected"
]


class CandidateResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    email: str
    smtp_code: Optional[int] = None
    status: CandidateStatus
    method: str


class EmailVerifyOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    best_email: Optional[str] = None
    confidence: int = Field(..., ge=0, le=100)
    verification_status: VerificationStatus
    mx_provider: Optional[str] = None
    is_catch_all: bool = False
    candidates: list[CandidateResult] = Field(default_factory=list)


# ── Name parsing & pattern generation ───────────────────────────────────

_PREFIXES = {"dr", "mr", "mrs", "ms", "miss", "prof"}
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
# Pattern order = ranking order. First valid candidate in this order
# becomes best_email. Each entry is a (label, builder) pair where
# `builder(first, last)` returns the local-part or None to skip.
_PATTERNS: list[tuple[str, callable]] = [
    ("first.last", lambda f, l: f"{f}.{l}" if l else None),
    ("first", lambda f, l: f),
    ("flast", lambda f, l: f"{f[0]}{l}" if l else None),
    ("firstlast", lambda f, l: f"{f}{l}" if l else None),
    ("last.first", lambda f, l: f"{l}.{f}" if l else None),
    ("f.last", lambda f, l: f"{f[0]}.{l}" if l else None),
    ("first_last", lambda f, l: f"{f}_{l}" if l else None),
    ("firstl", lambda f, l: f"{f}{l[0]}" if l else None),
]


def _strip_token(token: str) -> str:
    """Lowercase and strip a trailing dot."""
    return token.lower().rstrip(".")


def _parse_name(name: str) -> tuple[list[str], list[str]]:
    """Return `(first_variants, last_variants)` from a raw display name.

    Both lists may be empty (single-token names produce an empty
    `last_variants`). Variants exist for hyphenated/compound forms.
    """
    # Split on whitespace; ignore commas (handles "Doe, Jane" → ["doe,", "jane"]).
    raw_tokens = [_strip_token(t.rstrip(",")) for t in name.split() if t.strip()]
    tokens = [t for t in raw_tokens if t]

    # Strip leading prefixes and trailing suffixes. Repeat in case of
    # multiples like "Mr Dr Foo Bar Jr Sr" — defensive but cheap.
    while tokens and tokens[0] in _PREFIXES:
        tokens.pop(0)
    while tokens and tokens[-1] in _SUFFIXES:
        tokens.pop()

    if not tokens:
        return [], []
    if len(tokens) == 1:
        first = tokens[0]
        return _hyphen_variants(first), []

    first = tokens[0]
    last = tokens[-1]
    first_variants = _hyphen_variants(first)
    last_variants = _hyphen_variants(last)

    # Compound surname (3+ tokens) — also produce the joined form,
    # e.g. ["jean-pierre", "van", "der", "berg"] → "vanderberg".
    if len(tokens) >= 3:
        joined = "".join(tokens[1:])
        joined_variants = _hyphen_variants(joined)
        for v in joined_variants:
            if v not in last_variants:
                last_variants.append(v)

    return first_variants, last_variants


def _hyphen_variants(token: str) -> list[str]:
    """Return `[token]` if no hyphen, else `[token, token_without_hyphens]`."""
    if "-" not in token:
        return [token]
    return [token, token.replace("-", "")]


def _generate_candidates(name: str, domain: str) -> list[tuple[str, str]]:
    """Generate (email, method) pairs for a name+domain.

    Order matches `_PATTERNS` (most-likely first). Duplicates produced
    by hyphen/compound variants are de-duplicated while preserving the
    first occurrence (so ranking stays correct).
    """
    first_variants, last_variants = _parse_name(name)
    if not first_variants:
        return []

    domain_norm = domain.strip().lower().lstrip("@")
    seen: set[str] = set()
    out: list[tuple[str, str]] = []

    # Last-variants empty (single-word name) → use [None] so patterns
    # requiring `last` skip themselves cleanly.
    last_candidates = last_variants or [None]

    for label, build in _PATTERNS:
        for first in first_variants:
            for last in last_candidates:
                local = build(first, last)
                if not local:
                    continue
                email = f"{local}@{domain_norm}"
                if email in seen:
                    continue
                seen.add(email)
                out.append((email, f"pattern:{label}"))
    return out


# ── Raw async SMTP helpers ──────────────────────────────────────────────


class _SMTPClosed(Exception):
    """Server closed the connection unexpectedly."""


async def _smtp_recv(reader: asyncio.StreamReader) -> tuple[int, str]:
    """Read a (possibly multi-line) SMTP response.

    Returns `(code, full_text)`. Raises on timeout or premature close.
    Per RFC 5321, multi-line continuation lines have a `-` at index 3;
    the final line has a space.
    """
    lines: list[str] = []
    while True:
        raw = await asyncio.wait_for(
            reader.readline(), timeout=_SMTP_TIMEOUT_SECONDS
        )
        if not raw:
            raise _SMTPClosed("server closed before response complete")
        line = raw.decode("ascii", errors="replace").rstrip("\r\n")
        lines.append(line)
        if len(line) >= 4 and line[3] == " ":
            break
        if len(line) < 4:
            # Malformed but treat what we have as the final line.
            break

    final = lines[-1]
    code = int(final[:3]) if len(final) >= 3 and final[:3].isdigit() else 0
    return code, "\n".join(lines)


async def _smtp_send(writer: asyncio.StreamWriter, command: str) -> None:
    writer.write(f"{command}\r\n".encode("ascii"))
    await asyncio.wait_for(writer.drain(), timeout=_SMTP_TIMEOUT_SECONDS)


async def _smtp_close(writer: asyncio.StreamWriter) -> None:
    """Best-effort close; never raises."""
    try:
        writer.close()
        await asyncio.wait_for(writer.wait_closed(), timeout=_SMTP_TIMEOUT_SECONDS)
    except Exception:  # noqa: BLE001 — close is best-effort
        pass


async def _smtp_handshake(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    """Read banner, send EHLO, send MAIL FROM. Raises on any non-2xx."""
    code, _ = await _smtp_recv(reader)
    if not 200 <= code < 300:
        raise _SMTPClosed(f"unexpected banner code {code}")

    await _smtp_send(writer, f"EHLO {_HELO_DOMAIN}")
    code, _ = await _smtp_recv(reader)
    if not 200 <= code < 300:
        # Some legacy servers may not accept EHLO — try HELO.
        await _smtp_send(writer, f"HELO {_HELO_DOMAIN}")
        code, _ = await _smtp_recv(reader)
        if not 200 <= code < 300:
            raise _SMTPClosed(f"HELO/EHLO rejected (code={code})")

    await _smtp_send(writer, f"MAIL FROM:<{_VERIFY_SENDER}>")
    code, _ = await _smtp_recv(reader)
    if not 200 <= code < 300:
        raise _SMTPClosed(f"MAIL FROM rejected (code={code})")


async def _check_catch_all(mx_host: str, domain: str) -> Optional[bool]:
    """Probe the MX with a randomised fake recipient.

    Returns `True` (catch-all), `False` (not catch-all), or `None` if
    the probe was inconclusive (connection failed, timeout, etc.) — the
    caller treats `None` as "not catch-all" and proceeds to verify.
    """
    probe = f"flash-probe-{uuid.uuid4().hex[:12]}@{domain}"
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(mx_host, _SMTP_PORT),
            timeout=_SMTP_CONNECT_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "smtp_catch_all_connect_failed",
            mx_host=mx_host,
            error=str(exc),
        )
        return None

    try:
        await _smtp_handshake(reader, writer)
        await _smtp_send(writer, f"RCPT TO:<{probe}>")
        code, _ = await _smtp_recv(reader)
        await _smtp_send(writer, "QUIT")
    except (asyncio.TimeoutError, _SMTPClosed, OSError) as exc:
        logger.warning(
            "smtp_catch_all_probe_failed",
            mx_host=mx_host,
            error=str(exc),
        )
        await _smtp_close(writer)
        return None
    finally:
        await _smtp_close(writer)

    if code == 250:
        return True
    if code in (550, 551, 552, 553):
        return False
    # Anything else (421 temp, 4xx greylist, etc.) — inconclusive.
    return None


async def _smtp_verify(
    mx_host: str, emails: list[str]
) -> Optional[dict[str, int]]:
    """Open one connection and send RCPT TO per email.

    Returns a dict mapping email → SMTP code. `None` if the connection
    failed entirely (caller treats as "all unknown"). Partial results
    are NOT returned — a half-finished SMTP exchange is untrusted.
    """
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(mx_host, _SMTP_PORT),
            timeout=_SMTP_CONNECT_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "smtp_verify_connect_failed",
            mx_host=mx_host,
            error=str(exc),
        )
        return None

    results: dict[str, int] = {}
    try:
        await _smtp_handshake(reader, writer)
        for email in emails:
            await _smtp_send(writer, f"RCPT TO:<{email}>")
            code, _ = await _smtp_recv(reader)
            results[email] = code
        await _smtp_send(writer, "QUIT")
    except (asyncio.TimeoutError, _SMTPClosed, OSError) as exc:
        logger.warning(
            "smtp_verify_aborted",
            mx_host=mx_host,
            error=str(exc),
            verified_so_far=len(results),
        )
        await _smtp_close(writer)
        # Partial results are not trusted — surface as connection failure.
        return None
    finally:
        await _smtp_close(writer)

    return results


# ── Result assembly ─────────────────────────────────────────────────────


def _classify_code(code: int) -> CandidateStatus:
    if code == 250:
        return "valid"
    if code in (550, 551, 552, 553):
        return "invalid"
    return "unknown"


def _assemble_output(
    candidates: list[tuple[str, str]],
    smtp_results: Optional[dict[str, int]],
    is_catch_all: bool,
    mx_provider: Optional[str],
    no_mx: bool,
) -> EmailVerifyOutput:
    """Build the final EmailVerifyOutput. See docstring decisions for
    confidence + verification_status rules."""
    if no_mx:
        return EmailVerifyOutput(
            best_email=None,
            confidence=_CONF_NO_MX,
            verification_status="no_mx",
            mx_provider=mx_provider,
            is_catch_all=False,
            candidates=[
                CandidateResult(email=e, smtp_code=None, status="unknown", method=m)
                for e, m in candidates
            ],
        )

    # Build per-candidate results.
    if is_catch_all:
        results = [
            CandidateResult(
                email=e, smtp_code=None, status="catch_all", method=m
            )
            for e, m in candidates
        ]
    elif smtp_results is None:
        # Verification connection failed.
        results = [
            CandidateResult(
                email=e, smtp_code=None, status="unknown", method=m
            )
            for e, m in candidates
        ]
    else:
        results = [
            CandidateResult(
                email=e,
                smtp_code=smtp_results.get(e),
                status=_classify_code(smtp_results.get(e, 0))
                if e in smtp_results
                else "unknown",
                method=m,
            )
            for e, m in candidates
        ]

    # Pick best_email + derive verification_status + confidence.
    if is_catch_all:
        best = next((r for r in results if r.status == "catch_all"), None)
        return EmailVerifyOutput(
            best_email=best.email if best else None,
            confidence=_CONF_VERIFIED_BUT_CATCH_ALL if best else _CONF_CATCH_ALL_ONLY,
            verification_status="catch_all",
            mx_provider=mx_provider,
            is_catch_all=True,
            candidates=results,
        )

    if smtp_results is None:
        return EmailVerifyOutput(
            best_email=None,
            confidence=_CONF_UNVERIFIABLE,
            verification_status="unverifiable",
            mx_provider=mx_provider,
            is_catch_all=False,
            candidates=results,
        )

    valid = next((r for r in results if r.status == "valid"), None)
    if valid is not None:
        return EmailVerifyOutput(
            best_email=valid.email,
            confidence=_CONF_VERIFIED,
            verification_status="verified",
            mx_provider=mx_provider,
            is_catch_all=False,
            candidates=results,
        )

    # No valid; check if every attempt was a hard reject.
    attempted = [r for r in results if r.smtp_code is not None]
    if attempted and all(r.status == "invalid" for r in attempted):
        return EmailVerifyOutput(
            best_email=None,
            confidence=_CONF_UNVERIFIABLE,
            verification_status="all_rejected",
            mx_provider=mx_provider,
            is_catch_all=False,
            candidates=results,
        )

    # Mixed unknowns / no SMTP attempt — degrade to unverifiable.
    return EmailVerifyOutput(
        best_email=None,
        confidence=_CONF_UNVERIFIABLE,
        verification_status="unverifiable",
        mx_provider=mx_provider,
        is_catch_all=False,
        candidates=results,
    )


# ── MCP server ──────────────────────────────────────────────────────────


class EmailVerifierMCPServer(BaseMCPServer):
    name: ClassVar[str] = "verify_emails"
    description: ClassVar[str] = (
        "Generate candidate email addresses from a person's name and "
        "company domain, then verify via SMTP. Returns the best "
        "verified email with confidence score."
    )
    input_schema: ClassVar[type[BaseModel]] = EmailVerifyInput
    output_schema: ClassVar[type[BaseModel]] = EmailVerifyOutput

    async def _execute(self, params: EmailVerifyInput) -> EmailVerifyOutput:  # type: ignore[override]
        # Step 1 — candidates: either explicit list or generated.
        if params.custom_candidates:
            candidates = [(e, "custom") for e in params.custom_candidates]
        else:
            candidates = _generate_candidates(params.name, params.domain)

        # Step 2 — MX lookup via the registry. Lazy import avoids an
        # import-cycle hazard at package-load time.
        from src.mcp_servers.registry import registry

        mx_resp = await registry.call(
            "dns_mx_lookup",
            {"domain": params.domain, "record_types": ["MX"]},
        )

        if mx_resp.status != "success" or mx_resp.data is None:
            logger.warning(
                "email_verify_mx_lookup_failed",
                domain=params.domain,
                error=mx_resp.error_message,
            )
            return _assemble_output(
                candidates=candidates,
                smtp_results=None,
                is_catch_all=False,
                mx_provider=None,
                no_mx=True,
            )

        mx_records = mx_resp.data.get("mx") or []
        mx_provider = mx_resp.data.get("inferred_email_provider")
        if not mx_records:
            return _assemble_output(
                candidates=candidates,
                smtp_results=None,
                is_catch_all=False,
                mx_provider=mx_provider,
                no_mx=True,
            )

        # Top-priority host (dns_mx server already sorts ascending).
        mx_host = mx_records[0]["host"]
        domain_norm = params.domain.strip().lower().lstrip("@")

        # Step 3 — catch-all probe. Inconclusive → treat as not catch-all.
        catch_all_result = await _check_catch_all(mx_host, domain_norm)
        is_catch_all = bool(catch_all_result)

        # Step 4 — verification (skipped on catch-all domain since 250s
        # are meaningless there).
        smtp_results: Optional[dict[str, int]] = None
        if not is_catch_all and candidates:
            emails = [e for e, _ in candidates]
            smtp_results = await _smtp_verify(mx_host, emails)

        # Step 5 — assemble + score.
        return _assemble_output(
            candidates=candidates,
            smtp_results=smtp_results,
            is_catch_all=is_catch_all,
            mx_provider=mx_provider,
            no_mx=False,
        )


__all__ = [
    "CandidateResult",
    "EmailVerifierMCPServer",
    "EmailVerifyInput",
    "EmailVerifyOutput",
    "_check_catch_all",
    "_generate_candidates",
    "_parse_name",
    "_smtp_verify",
]
