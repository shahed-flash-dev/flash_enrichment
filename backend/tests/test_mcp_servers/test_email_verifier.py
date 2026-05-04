"""Tests for the email_verifier MCP server.

`asyncio.open_connection` is patched to return a `_ScriptedSMTP` fake
that pretends to be both reader and writer — preloaded with the SMTP
banner, then each `write()` advances to the next scripted response. The
registry's `dns_mx_lookup` call is patched the same way as in
`test_ddg_search.py` (a MagicMock with `.call = AsyncMock`).
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.mcp_servers.email_verifier import (
    EmailVerifierMCPServer,
    _generate_candidates,
    _parse_name,
)
from src.schemas.common import MCPToolResponse


# ── Fake SMTP connection ────────────────────────────────────────────────


class _ScriptedSMTP:
    """Mock SMTP connection — acts as both StreamReader and StreamWriter.

    Construct with a list of responses. The first entry is the banner
    (loaded into the read buffer immediately, before any write). Each
    subsequent `write()` advances to the next scripted response.

    Each response may be a multi-line SMTP reply separated by `\r\n`
    (e.g. `"250-mail.example.com\r\n250 PIPELINING"`).
    """

    def __init__(self, script: list[str], *, raise_on_readline: BaseException | None = None) -> None:
        self._script = list(script)
        self._buffer: list[bytes] = []
        self.writes: list[str] = []
        self.closed = False
        self._raise_on_readline = raise_on_readline
        # Pre-load banner.
        if self._script:
            self._enqueue(self._script.pop(0))

    def _enqueue(self, response: str) -> None:
        for line in response.split("\r\n"):
            if line:
                self._buffer.append(line.encode("ascii") + b"\r\n")

    # — writer interface —
    def write(self, data: bytes) -> None:
        self.writes.append(data.decode("ascii", errors="replace").rstrip("\r\n"))
        if self._script:
            self._enqueue(self._script.pop(0))

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    # — reader interface —
    async def readline(self) -> bytes:
        if self._raise_on_readline is not None and not self._buffer:
            raise self._raise_on_readline
        if not self._buffer:
            return b""
        return self._buffer.pop(0)


def _patch_open_connection(mocker, *smtps) -> AsyncMock:
    """Queue scripted SMTP sessions for sequential `open_connection` calls.

    Pass `Exception` instances/classes to make a particular open-call
    raise instead of returning a session — used to simulate a connection
    failure on (say) the verification step while catch-all succeeded.
    """
    queue = list(smtps)

    async def _open(host, port):
        if not queue:
            raise AssertionError(
                f"unexpected extra open_connection({host!r}, {port!r})"
            )
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, type) and issubclass(item, BaseException):
            raise item()
        return item, item

    return mocker.patch(
        "src.mcp_servers.email_verifier.asyncio.open_connection",
        side_effect=_open,
    )


def _patch_dns(
    mocker,
    *,
    mx: list[dict] | None = None,
    inferred: str | None = None,
    status: str = "success",
) -> MagicMock:
    """Make `registry.call('dns_mx_lookup', ...)` return canned data."""
    response = MCPToolResponse(
        status=status,
        data={
            "domain": "acme.com",
            "mx": mx or [],
            "a": [],
            "cname": [],
            "ns": [],
            "txt": [],
            "inferred_email_provider": inferred,
            "inferred_hosting": None,
            "inferred_dns_provider": None,
        }
        if status == "success"
        else None,
        error_message=None if status == "success" else "boom",
        duration_ms=1,
    )
    fake_registry = MagicMock()
    fake_registry.call = AsyncMock(return_value=response)
    mocker.patch("src.mcp_servers.registry.registry", fake_registry)
    return fake_registry


# Helper: build a successful SMTP transcript for N candidates.
# Order: banner → EHLO reply → MAIL FROM reply → N × RCPT TO replies → QUIT reply
def _smtp_script(banner_code: int = 220, ehlo: int = 250, mail_from: int = 250,
                 rcpt_codes: list[int] | None = None, quit_code: int = 221) -> list[str]:
    script = [f"{banner_code} mx.example.com ESMTP", f"{ehlo} OK", f"{mail_from} OK"]
    for code in rcpt_codes or []:
        script.append(f"{code} response")
    script.append(f"{quit_code} bye")
    return script


# ── Pure-function tests: name parsing ───────────────────────────────────


def test_parse_name_priya_sharma_two_tokens() -> None:
    first, last = _parse_name("Priya Sharma")
    assert first == ["priya"]
    assert last == ["sharma"]


def test_generate_candidates_priya_sharma_full_pattern_set() -> None:
    """All eight patterns produced for a clean two-token name."""
    candidates = _generate_candidates("Priya Sharma", "acme.com")
    emails = [e for e, _ in candidates]
    assert emails == [
        "priya.sharma@acme.com",  # first.last (most preferred)
        "priya@acme.com",          # first
        "psharma@acme.com",        # flast
        "priyasharma@acme.com",    # firstlast
        "sharma.priya@acme.com",   # last.first
        "p.sharma@acme.com",       # f.last
        "priya_sharma@acme.com",   # first_last
        "priyas@acme.com",         # firstl
    ]


def test_generate_candidates_strips_prefix_and_suffix() -> None:
    """`Dr. Raj Kumar Jr.` → first=raj, last=kumar (middle dropped)."""
    candidates = _generate_candidates("Dr. Raj Kumar Jr.", "x.com")
    emails = [e for e, _ in candidates]
    # First-priority pattern first
    assert emails[0] == "raj.kumar@x.com"
    # Compound full_last variant also produced
    assert "raj.kumar@x.com" in emails


def test_generate_candidates_single_word_name_skips_last_required_patterns() -> None:
    """`Prince` → only the patterns that don't need `last` survive."""
    candidates = _generate_candidates("Prince", "x.com")
    emails = [e for e, _ in candidates]
    assert "prince@x.com" in emails
    # Anything containing dot/underscore/concat would require last.
    assert all("." not in e.split("@")[0] for e in emails)
    assert all("_" not in e.split("@")[0] for e in emails)
    # Just `prince` with no last-name-derived suffix.
    assert emails == ["prince@x.com"]


def test_generate_candidates_hyphenated_first_emits_both_variants() -> None:
    """`Mary-Jane Watson` → `mary-jane.watson@` AND `maryjane.watson@`."""
    candidates = _generate_candidates("Mary-Jane Watson", "x.com")
    emails = [e for e, _ in candidates]
    assert "mary-jane.watson@x.com" in emails
    assert "maryjane.watson@x.com" in emails


# ── End-to-end via execute() ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_custom_candidates_skip_generation_and_get_verified(mocker) -> None:
    """`custom_candidates=['ceo@acme.com']` → no name patterns, just verify that one."""
    _patch_dns(mocker, mx=[{"host": "mx.acme.com", "priority": 10}])
    catch_all = _ScriptedSMTP(_smtp_script(rcpt_codes=[550]))
    verify = _ScriptedSMTP(_smtp_script(rcpt_codes=[250]))
    _patch_open_connection(mocker, catch_all, verify)

    response = await EmailVerifierMCPServer().execute(
        {"name": "ignored", "domain": "acme.com", "custom_candidates": ["ceo@acme.com"]}
    )

    assert response.status == "success"
    data = response.data
    assert data is not None
    assert len(data["candidates"]) == 1
    assert data["candidates"][0]["email"] == "ceo@acme.com"
    assert data["candidates"][0]["method"] == "custom"
    assert data["best_email"] == "ceo@acme.com"
    assert data["verification_status"] == "verified"


@pytest.mark.asyncio
async def test_no_mx_records_short_circuits_with_no_mx_status(mocker) -> None:
    """Empty MX list → no_mx, confidence=0, SMTP never opened."""
    _patch_dns(mocker, mx=[])
    open_mock = mocker.patch(
        "src.mcp_servers.email_verifier.asyncio.open_connection",
        new=AsyncMock(),
    )

    response = await EmailVerifierMCPServer().execute(
        {"name": "Priya Sharma", "domain": "no-mail.invalid"}
    )

    data = response.data
    assert data is not None
    assert data["verification_status"] == "no_mx"
    assert data["confidence"] == 0
    assert data["best_email"] is None
    open_mock.assert_not_called()


@pytest.mark.asyncio
async def test_catch_all_domain_marks_all_candidates_and_picks_best(mocker) -> None:
    """RCPT TO of UUID probe returns 250 → catch-all; verification skipped."""
    _patch_dns(mocker, mx=[{"host": "mx.acme.com", "priority": 10}])
    catch_all = _ScriptedSMTP(_smtp_script(rcpt_codes=[250]))
    # Only one open_connection should fire — verification is skipped.
    _patch_open_connection(mocker, catch_all)

    response = await EmailVerifierMCPServer().execute(
        {"name": "Priya Sharma", "domain": "acme.com"}
    )

    data = response.data
    assert data is not None
    assert data["is_catch_all"] is True
    assert data["verification_status"] == "catch_all"
    assert data["confidence"] == 55
    assert data["best_email"] == "priya.sharma@acme.com"  # first pattern wins
    assert all(c["status"] == "catch_all" for c in data["candidates"])


@pytest.mark.asyncio
async def test_successful_verification_returns_first_valid_at_88_confidence(mocker) -> None:
    """Catch-all 550, verification 250 for first + 550 for the rest."""
    _patch_dns(mocker, mx=[{"host": "mx.acme.com", "priority": 10}])
    catch_all = _ScriptedSMTP(_smtp_script(rcpt_codes=[550]))
    # 8 generated candidates; first valid, rest invalid.
    verify = _ScriptedSMTP(_smtp_script(rcpt_codes=[250] + [550] * 7))
    _patch_open_connection(mocker, catch_all, verify)

    response = await EmailVerifierMCPServer().execute(
        {"name": "Priya Sharma", "domain": "acme.com"}
    )

    data = response.data
    assert data is not None
    assert data["is_catch_all"] is False
    assert data["verification_status"] == "verified"
    assert data["confidence"] == 88
    assert data["best_email"] == "priya.sharma@acme.com"
    valid = [c for c in data["candidates"] if c["status"] == "valid"]
    assert len(valid) == 1
    assert valid[0]["smtp_code"] == 250


@pytest.mark.asyncio
async def test_all_candidates_rejected_yields_all_rejected_status(mocker) -> None:
    """Every RCPT TO returns 550 → all_rejected, best_email=None."""
    _patch_dns(mocker, mx=[{"host": "mx.acme.com", "priority": 10}])
    catch_all = _ScriptedSMTP(_smtp_script(rcpt_codes=[550]))
    verify = _ScriptedSMTP(_smtp_script(rcpt_codes=[550] * 8))
    _patch_open_connection(mocker, catch_all, verify)

    response = await EmailVerifierMCPServer().execute(
        {"name": "Priya Sharma", "domain": "acme.com"}
    )

    data = response.data
    assert data is not None
    assert data["verification_status"] == "all_rejected"
    assert data["best_email"] is None
    assert all(c["status"] == "invalid" for c in data["candidates"])


@pytest.mark.asyncio
async def test_smtp_connection_failure_yields_unverifiable(mocker) -> None:
    """Both opens raise ConnectionRefusedError → unverifiable, conf=35."""
    _patch_dns(mocker, mx=[{"host": "mx.acme.com", "priority": 10}])
    _patch_open_connection(
        mocker,
        ConnectionRefusedError("catch-all probe failed"),
        ConnectionRefusedError("verify failed"),
    )

    response = await EmailVerifierMCPServer().execute(
        {"name": "Priya Sharma", "domain": "acme.com"}
    )

    data = response.data
    assert data is not None
    assert data["verification_status"] == "unverifiable"
    assert data["confidence"] == 35
    assert data["best_email"] is None
    assert all(c["status"] == "unknown" for c in data["candidates"])
    assert all(c["smtp_code"] is None for c in data["candidates"])


@pytest.mark.asyncio
async def test_smtp_timeout_during_verification_returns_unverifiable(mocker) -> None:
    """Timeout mid-verification → no partial trust, unverifiable."""
    _patch_dns(mocker, mx=[{"host": "mx.acme.com", "priority": 10}])
    catch_all = _ScriptedSMTP(_smtp_script(rcpt_codes=[550]))
    # Verify session: banner OK, EHLO OK, MAIL FROM OK, then timeout
    # mid-RCPT — only banner+ehlo+mail_from in script, no rcpt response.
    verify = _ScriptedSMTP(
        ["220 mx.acme.com ESMTP", "250 OK", "250 OK"],
        raise_on_readline=asyncio.TimeoutError(),
    )
    _patch_open_connection(mocker, catch_all, verify)

    response = await EmailVerifierMCPServer().execute(
        {"name": "Priya Sharma", "domain": "acme.com"}
    )

    data = response.data
    assert data is not None
    assert data["verification_status"] == "unverifiable"
    assert data["confidence"] == 35
    assert data["best_email"] is None


@pytest.mark.asyncio
async def test_mx_provider_is_passed_through_to_output(mocker) -> None:
    """`inferred_email_provider` from dns_mx_lookup → output.mx_provider."""
    _patch_dns(
        mocker,
        mx=[{"host": "aspmx.l.google.com", "priority": 1}],
        inferred="google_workspace",
    )
    catch_all = _ScriptedSMTP(_smtp_script(rcpt_codes=[550]))
    verify = _ScriptedSMTP(_smtp_script(rcpt_codes=[250] + [550] * 7))
    _patch_open_connection(mocker, catch_all, verify)

    response = await EmailVerifierMCPServer().execute(
        {"name": "Priya Sharma", "domain": "acme.com"}
    )

    data = response.data
    assert data is not None
    assert data["mx_provider"] == "google_workspace"
