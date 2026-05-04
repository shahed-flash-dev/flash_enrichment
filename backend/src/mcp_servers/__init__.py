"""MCP servers package.

Importing this package registers every available MCP tool into the
module-level `registry` singleton from `registry.py`. Agents and tests
that want the global tool set should `from src.mcp_servers import registry`
— that import is what triggers the side-effectful registrations below.
"""
from __future__ import annotations

from src.mcp_servers.base_mcp_server import BaseMCPServer
from src.mcp_servers.db_cache import DBCacheMCPServer
from src.mcp_servers.ddg_search import DDGSearchMCPServer
from src.mcp_servers.dns_mx_lookup import DNSMXLookupMCPServer
from src.mcp_servers.email_verifier import EmailVerifierMCPServer
from src.mcp_servers.registry import MCPServerRegistry, registry
from src.mcp_servers.tech_signatures import TechSignaturesMCPServer
from src.mcp_servers.web_crawler import WebCrawlerMCPServer

# ── Tool registration ────────────────────────────────────────────────────
# Order doesn't matter — registry rejects duplicates loudly.
registry.register(DBCacheMCPServer())
registry.register(WebCrawlerMCPServer())
registry.register(DDGSearchMCPServer())
registry.register(DNSMXLookupMCPServer())
registry.register(TechSignaturesMCPServer())
registry.register(EmailVerifierMCPServer())

__all__ = [
    "BaseMCPServer",
    "DBCacheMCPServer",
    "DDGSearchMCPServer",
    "DNSMXLookupMCPServer",
    "EmailVerifierMCPServer",
    "MCPServerRegistry",
    "TechSignaturesMCPServer",
    "WebCrawlerMCPServer",
    "registry",
]
