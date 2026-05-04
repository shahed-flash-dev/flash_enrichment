"""Tech stack signature matcher MCP server.

Loads a JSON catalogue of technology fingerprints once at module import
and matches arbitrary HTML / headers / cookies / DNS inputs against it.

Matching is substring + case-insensitive. Patterns are lowercased once
at load time; inputs are lowercased once per call. The whole match for
the full catalogue completes well under 10ms — pure CPU, no I/O — so
`_execute` stays `async def` (the ABC requires it) but never awaits.

Confidence aggregation: per detected technology, `confidence = max` of
the matching signatures, bumped by +5 (capped at 99) when two or more
signatures match independently. Multiple corroborating signals genuinely
raise our certainty, but never to 100% — pattern matching alone can't
guarantee anything.

Failure mode: a malformed signature JSON file raises at import time, on
purpose. A broken catalogue means every detection is suspect; better to
crash the app at startup than silently mis-classify for weeks.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar, Literal, Optional

import structlog
from pydantic import BaseModel, ConfigDict, Field

from src.mcp_servers.base_mcp_server import BaseMCPServer

logger = structlog.get_logger(__name__)


SignatureType = Literal[
    "script", "html", "header", "cookie", "meta", "dns_mx", "dns_ns"
]


# ── Catalogue schema (used both to parse JSON and as in-memory model) ───


class TechSignature(BaseModel):
    """One detection rule for a technology."""

    model_config = ConfigDict(from_attributes=True)

    type: SignatureType
    pattern: str = Field(..., min_length=1)
    confidence: int = Field(..., ge=0, le=100)


class TechDefinition(BaseModel):
    """A technology entry in the signature catalogue."""

    model_config = ConfigDict(from_attributes=True)

    tech_name: str = Field(..., min_length=1)
    category: str = Field(..., min_length=1)
    signatures: list[TechSignature] = Field(..., min_length=1)


_SIGNATURES_PATH = Path(__file__).parent.parent / "data" / "tech_signatures.json"


def _load_signatures() -> list[TechDefinition]:
    """Read and validate the signature catalogue. Raises on any defect."""
    with _SIGNATURES_PATH.open(encoding="utf-8") as f:
        raw = json.load(f)

    techs = [TechDefinition.model_validate(entry) for entry in raw]

    # Duplicate tech_name would produce two rows in the output for the
    # same product — confusing for downstream agents. Fail loudly.
    seen: set[str] = set()
    for t in techs:
        if t.tech_name in seen:
            raise ValueError(
                f"duplicate tech_name in signature DB: {t.tech_name}"
            )
        seen.add(t.tech_name)

    # Pre-lowercase every pattern so the hot loop doesn't re-lower per call.
    for t in techs:
        for s in t.signatures:
            s.pattern = s.pattern.lower()

    logger.info("tech_signatures_loaded", count=len(techs))
    return techs


# Module-level singleton. Tests that need a different DB construct their
# own list of TechDefinition and patch this symbol.
SIGNATURE_DB: list[TechDefinition] = _load_signatures()


# ── I/O schemas ──────────────────────────────────────────────────────────


class TechSigInput(BaseModel):
    """Inputs come from upstream MCP servers — web_crawl + dns_mx_lookup."""

    model_config = ConfigDict(from_attributes=True)

    html: Optional[str] = None
    script_sources: list[str] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    cookies: dict[str, str] = Field(default_factory=dict)
    meta_tags: dict[str, str] = Field(default_factory=dict)
    dns_mx_hosts: list[str] = Field(default_factory=list)
    dns_ns_hosts: list[str] = Field(default_factory=list)


class DetectedTech(BaseModel):
    """One technology detected on the target site."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    category: str
    confidence: int = Field(..., ge=0, le=100)
    detection_methods: list[str]


class TechSigOutput(BaseModel):
    """Sorted highest-confidence-first."""

    model_config = ConfigDict(from_attributes=True)

    technologies: list[DetectedTech] = Field(default_factory=list)
    total_detected: int = 0


# ── Matching internals ──────────────────────────────────────────────────


class _NormalizedInputs(BaseModel):
    """All input values pre-lowercased so the matcher is just `in` checks."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    html: str
    script_sources: list[str]
    header_pairs: list[tuple[str, str]]
    cookie_names: list[str]
    meta_pairs: list[tuple[str, str]]
    dns_mx_hosts: list[str]
    dns_ns_hosts: list[str]


def _normalize_inputs(params: TechSigInput) -> _NormalizedInputs:
    return _NormalizedInputs(
        html=(params.html or "").lower(),
        script_sources=[s.lower() for s in params.script_sources],
        header_pairs=[(k.lower(), v.lower()) for k, v in params.headers.items()],
        cookie_names=[k.lower() for k in params.cookies.keys()],
        meta_pairs=[(k.lower(), v.lower()) for k, v in params.meta_tags.items()],
        dns_mx_hosts=[h.lower() for h in params.dns_mx_hosts],
        dns_ns_hosts=[h.lower() for h in params.dns_ns_hosts],
    )


def _signature_matches(sig: TechSignature, n: _NormalizedInputs) -> bool:
    """Substring check for one signature against the normalized inputs."""
    p = sig.pattern  # pre-lowercased at load time
    if sig.type == "script":
        return any(p in s for s in n.script_sources)
    if sig.type == "html":
        return p in n.html
    if sig.type == "header":
        # Header rules match against either the field name or its value.
        return any(p in name or p in value for name, value in n.header_pairs)
    if sig.type == "cookie":
        # Cookie *names* only — values are session tokens / GUIDs / noise.
        return any(p in name for name in n.cookie_names)
    if sig.type == "meta":
        return any(p in name or p in value for name, value in n.meta_pairs)
    if sig.type == "dns_mx":
        return any(p in h for h in n.dns_mx_hosts)
    if sig.type == "dns_ns":
        return any(p in h for h in n.dns_ns_hosts)
    return False  # unreachable — Literal exhausts SignatureType


# ── MCP server ───────────────────────────────────────────────────────────


class TechSignaturesMCPServer(BaseMCPServer):
    """The tech_signatures tool. Pure pattern matching, no LLM."""

    name: ClassVar[str] = "tech_signatures"
    description: ClassVar[str] = (
        "Detect technologies used by a website by matching HTML, "
        "headers, cookies, and DNS records against known signatures."
    )
    input_schema: ClassVar[type[BaseModel]] = TechSigInput
    output_schema: ClassVar[type[BaseModel]] = TechSigOutput

    async def _execute(self, params: TechSigInput) -> TechSigOutput:  # type: ignore[override]
        normalized = _normalize_inputs(params)
        detected: list[DetectedTech] = []

        for tech in SIGNATURE_DB:
            matched = [s for s in tech.signatures if _signature_matches(s, normalized)]
            if not matched:
                continue

            max_conf = max(s.confidence for s in matched)
            if len(matched) >= 2:
                # Multiple independent signals → bump but never to 100.
                max_conf = min(99, max_conf + 5)

            detected.append(
                DetectedTech(
                    name=tech.tech_name,
                    category=tech.category,
                    confidence=max_conf,
                    detection_methods=[f"{s.type}:{s.pattern}" for s in matched],
                )
            )

        # Highest confidence first; Python sort is stable so equal-
        # confidence entries keep catalogue order.
        detected.sort(key=lambda d: d.confidence, reverse=True)

        return TechSigOutput(
            technologies=detected, total_detected=len(detected)
        )


__all__ = [
    "DetectedTech",
    "SIGNATURE_DB",
    "TechDefinition",
    "TechSigInput",
    "TechSigOutput",
    "TechSignature",
    "TechSignaturesMCPServer",
    "_load_signatures",
]
