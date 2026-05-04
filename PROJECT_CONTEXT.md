
### 4.2 Multi-Agent Design (Topic 2 — COMPLETED)

#### Splitting Principle:
Split by: (1) different tool sets, (2) different thinking depth, (3) independence for parallel execution.

#### Agents:

**Agent 1 — Manager:** Only NLP-facing agent. Understands user, routes subtasks via JSON, collects results, presents in natural language. Does NOT research. Single call per interaction. Decides batch strategy and how workers should approach data.

**Task Manager (Code, NOT AI):** Queue between Manager and workers. Batches (10-50 leads), prioritizes easy leads first, manages parallelization, tracks dependencies (Email waits for People Finder), rate limits APIs, tracks progress, handles retries. Built with Redis+Bull or PostgreSQL queue.

**Agent 2 — People Finder:** Finds people by role at companies. Tools: Google search, web crawler, LinkedIn public parser. Returns: name, title, source, LinkedIn, confidence. Does NOT find emails.

**Agent 3 — Tech Stack Analyzer:** Detects technologies via website crawling. 90% pattern matching (signature database), 10% AI for edge cases. Signatures: JS includes, meta tags, cookies, DNS, HTTP headers. Starts with 50-100 tools.

**Agent 4 — Email Generator & Verifier:** Generates email patterns (pure code). Sends ENTIRE candidate list to verification API in ONE call. API handles MX/SMTP/catch-all internally, returns step-by-step status codes. 95% code, tiny model for unusual names only.

**Agent 5 — Company Intelligence:** Finds firmographics. Tools: Google, web crawler, job boards, Crunchbase free API. Returns: industry, size, location, funding, news, hiring signals.

**Agent 6 — Product Fit Analyzer (DIFFERENTIATOR):** Pure reasoning on collected data from all agents + user's product description. Generates personalized outreach angles. Needs strongest model.

**Agent 7 — Verifier:** Cross-checks outputs vs source data. Different model family than workers. Runs on <75% confidence + random 10% sample. Catches hallucinations, adjusts confidence.

**Agent 8 — Upgrader (Background):** Reviews enrichment logs daily/weekly. Spots failure patterns, new methods, new signatures, calibration errors. Proposes improvements → human approves. Never auto-applies.

#### Step-by-Step Agent Instructions:
- Documented procedures per agent per data type, stored in database, versioned
- New methods discovered by agents → logged → Upgrader validates statistically → proposes as new instruction → human approves
- A/B testing possible on instruction sets

#### Flow:
User(NLP) → Manager → Task Manager → Workers(parallel where independent) → Verifier(spot-check) → Manager → User

---

### 4.3 Model Selection Per Agent (Topic 3 — COMPLETED)

#### Assignments:

| Agent | Reasoning | Model Size | Examples | Cost/5K Leads |
|---|---|---|---|---|
| Manager | Strong | Large 70B+ | Qwen-72B, LLaMA-70B, DeepSeek-V3 | ~$0.002 |
| People Finder | Moderate | Medium 14-34B | Qwen-14B, Mistral-Nemo, Gemma-27B | ~$0.60 |
| Tech Stack | Minimal | Small/Code | Phi-3-mini / pure code | ~$0.05 |
| Email Gen | Almost none | Tiny/Code | Qwen-2.5-3B / pure code | ~$0.02 |
| Company Intel | Moderate | Medium 14-34B | Qwen-14B, Mistral-Nemo | ~$0.60 |
| Product Fit | Strong | Large 70B+ | Qwen-72B, DeepSeek-V3 | ~$7.50 |
| Verifier | Strong+Different | Large (diff family) | Mistral Large if workers=Qwen | ~$1.20 |
| Upgrader | Strong | Large | Any large | ~$0.05/day |

**Total AI: ~$10/5K leads (~$0.002/lead)**
**Total with crawling: ~$0.02-0.05/lead**
**Suggested price: $0.50-1.00/lead → 10-25x margins**

#### Key Rules:
- Verifier MUST use different model family than workers (prevents shared hallucination bias)
- Model assignments in config/database, NOT hardcoded (swap without code changes)
- A/B test models: 50% on Model A, 50% on Model B, compare accuracy
- Product Fit Analyzer gets strongest model — it's the premium feature

---

### 4.4 Data Enrichment Tools — Crawlers & APIs (Topic 4 — COMPLETED)

#### CRITICAL CONSTRAINT: Zero external paid/free-trial APIs for MVP. Everything self-built.
- No SerpAPI, no Serper.dev, no Google Custom Search
- No Crunchbase API (even free tier), no Proxycurl, no ZeroBounce
- No Google PageSpeed Insights API
- All search via DuckDuckGo unofficial library
- Paid APIs added later when revenue justifies it

#### Tool 1 — Web Crawler (BUILD — Day 1)
- **Light mode:** Simple HTTP request. Fast (<1s). Static sites, WordPress, /about pages.
- **Heavy mode:** Headless browser (Playwright/Puppeteer). 3-8s. React/Vue/Angular SPAs.
- **Auto-detect:** Start light → if HTML <1KB or "enable JavaScript" → retry heavy (~70% light works)
- **Returns:** cleaned text, page title, meta tags, raw HTML (for Tech Stack), script sources, HTTP headers, status code
- **Politeness:** robots.txt, 1-2s same-domain delay, rotate User-Agents, 10s timeout
- **Proxies:** Not for MVP. Add BrightData/Oxylabs ($5-15/GB) at scale.

#### Tool 2 — Search via DuckDuckGo (BUILD — Day 1)
- **Library:** `duckduckgo_search` by deedy5 (Python, unofficial, NOT DDG-endorsed)
- **Limitations:** Can break if DDG changes frontend, rate limiting ~20-30/min, possible IP bans, weaker B2B results than Google, less LinkedIn indexing
- **Mitigation:** 2-3s delays, rotate regions, exponential backoff retries
- **AGGRESSIVE CACHING:** Every result in DB with timestamp. Same query within 7-30 days = cache hit.
- **Abstraction layer:** Agents call `search()` not DDG directly → swappable to paid API later without agent code changes
- **Scale concern:** 5K leads × 3-5 searches = 15-25K searches at 20/min = 12-20 hours. OK for early, needs paid API at scale.

#### Tool 3 — DNS/MX Lookup (BUILD — Day 1)
- Pure code, free, <100ms. Node `dns.resolve()` / Python `dnspython`
- Returns: MX (email provider), A (hosting), CNAME (platform), NS (DNS provider), TXT (SPF/DKIM)
- Standalone utility, multiple agents share it

#### Tool 4 — Tech Stack Signature Matcher (BUILD — Week 2)
- Code-based pattern matching, NOT AI. Reference Wappalyzer open-source patterns.
- Signature DB: JSON mapping patterns → technologies (name, category, check type, regex, confidence)
- Start 50-100 popular tools, expand via Upgrader agent
- Examples: HubSpot=`hs-scripts.com`(95%), Cloudflare=`cf-ray` header(99%), Stripe=`js.stripe.com`(95%)

#### Tool 5 — LinkedIn Public Data (via DDG — Week 2)
- No direct scraping, no Proxycurl. DDG `site:linkedin.com/in/` queries only.
- Lower hit rate than Google but ToS-safe.
- Proxycurl added as premium tier later.

#### Tool 6 — Website Performance & Pain Analyzer (BUILD — Phase 2)
- Speed: headless browser timing (DOMContentLoaded, load event)
- Security: code-based SSL check + response header inspection (HSTS, CSP, X-Frame-Options)
- Images: parse HTML, check formats/lazy loading
- SEO: title, meta, structured data, sitemap, robots.txt, canonicals
- Accessibility: alt text, ARIA, heading hierarchy, lang attribute

#### Tool 7 — Job Board Scraper (BUILD — Phase 2)
- MVP: crawl company /careers, /jobs, /openings pages only
- Medium AI model extracts titles/departments
- Later: Indeed, LinkedIn Jobs, Naukri, Instahyre

#### Tool 8 — Company Database / Cache (BUILD — Day 1)
- Check own DB BEFORE any crawling/searching
- Cached = instant return, zero cost
- Freshness: contacts 30 days, tech stack 90 days, firmographics 180 days
- Moat: 10K users × 100 leads = 1M cached profiles

#### Total MVP External Cost: $0 (all self-built)
#### Future paid upgrades: Serper.dev, Proxycurl, ZeroBounce, PageSpeed API, Crunchbase

---

### 4.5 Confidence Scoring System (Topic 5 — COMPLETED)

**Rule-based scoring (NOT AI-generated), 0-100 scale.**

Source-based scores:
- Official company website (team/about page): 90-95%
- Two+ independent sources agreeing: 85-95%
- DDG snippet (not crawled): 65-75%
- Single third-party source: 60-75%
- AI-inferred from context: 50-65%
- Email SMTP verified valid: 85-92%
- Email catch-all domain: 45-60%
- Email no verification possible: 30-45%
- Tech via script/header: 90-99%
- Tech via indirect signal: 70-85%
- Cached <30 days: same score
- Cached 30-90 days: original minus 15%
- Cached 90+ days: original minus 30%

Adjustments: Verifier confirms +5-10%, Verifier flags → drops, multiple agents agree +10% (cap 98%)

UI: Green 80%+, Yellow 50-79%, Red <50%. Below 30% hidden by default. Click cell → source, method, URL, timestamp.

---

### 4.6 Table UI + Chat Panel (Topic 6 — COMPLETED)

**Frontend:** React (Next.js) + TanStack Table (free, handles 10K+ rows)

**Table:** CSV/Excel upload → auto-display → new columns added as enrichment arrives → confidence dots per cell → click for detail panel → sort/filter/search → bulk select → export CSV/Excel → real-time progress via WebSockets/SSE

**Chat Panel:** Right side, always visible. NLP input → Manager agent responds conversationally. Progress updates. Follow-up context support. Product description persists across requests.

**File Upload:** Drag-and-drop + file picker. CSV/XLSX/XLS. Auto-detect columns. Ambiguous mapping → chat asks user.

---

### 4.7 Business Model & Pricing (Topic 7 — COMPLETED)

**Single credit type (NOT dual like Clay). One credit = one unit of work.**

Per-action credits: Basic enrichment 2cr, Email+verify 3cr, Tech stack 1cr, Company intel 2cr, Pain signals 3cr, Product-fit 5cr, Full enrichment 10cr.

| Plan | Price | Credits/mo | Features |
|---|---|---|---|
| Free | $0 | 100 | Basic enrichment, 200 rows max |
| Starter | $49/mo | 1,000 | All types, 5K rows, product-fit |
| Growth | $149/mo | 5,000 | Priority processing, API access |
| Enterprise | Custom | 50,000+ | Dedicated support, custom agents, SLA |

Credits roll over on paid plans. Free resets monthly. Top-up at 20% premium.

---

### 4.8 Database Strategy (Topic 8 — COMPLETED)

**PostgreSQL primary.**

Core tables: companies (domain PK), people (FK company), enrichment_cache, search_cache (DDG), tech_signatures, enrichment_logs (for Upgrader), agent_instructions (versioned), users, credit_transactions.

Multi-tenancy: enrichment cache shared (public biz data), user data isolated.

Growth: every enrichment populates cache → 10K users × 100 leads = 1M profiles → majority instant cache hits after 1 year → cost drops, speed increases, moat builds.

---

### 4.9 Email Verification API (Topic 9 — COMPLETED)

**Standalone internal API. Pure code, not AI.**

Endpoint: POST /verify-emails. Input: candidate email list + domain.

Internal steps (in order):
1. MX Lookup → find mail server, determine provider
2. Catch-all Detection → test fake email, if accepted = catch-all
3. SMTP Verification → RCPT TO per candidate, log status codes
4. Best Candidate Selection → strongest signal, most common pattern

Output: per-email results (smtp_code, is_valid, is_catch_all, mx_provider, method) + best_email + confidence.

Rate limits: max 5 SMTP connections/min per mail server. Dedicated verification IP (separate from sending IP).

---

### 4.10 Website Pain Signal Engine (Topic 10 — COMPLETED)

**Standalone service. Domain → structured issue report.**

Categories:
- Performance: load time, page weight, HTTP requests, uncompressed assets, render-blocking scripts, no lazy loading
- Security: SSL grade, missing HSTS/CSP/X-Frame-Options/X-Content-Type-Options, server version exposed, mixed content
- SEO: missing title/meta/structured data/sitemap/robots.txt/canonical/OG tags, alt text %
- Accessibility: alt text, form labels, lang attribute, heading hierarchy, skip-to-content
- Best Practices: no favicon, no privacy policy, no cookie consent, missing redirects

Output: JSON per issue with category, check_name, status (pass/fail/warning), details, severity, relevance_tags (maps to product types: "CDN"→performance, "security"→security gaps).

---

### 4.11 Task Manager & Queue System (Topic 11 — COMPLETED)

**Bull (Redis-based) for MVP.**

Manager creates job → Task Manager splits into batches of 20-50 → independent agents parallel, dependent agents sequential → rate limiter enforced (DDG 20/min, crawl 2/s same domain, SMTP 5/min per server).

Priority: paid > free, Growth > Starter, small batches get slight boost.

Progress: WebSocket/SSE → Manager → user ("Batch 3/10, 127/500 done, ETA 15min"). Per-lead status in table (pending/processing/done/failed).

Retry: fail → retry 30s → retry 5min → mark failed + log for Upgrader.

---

### 4.12 Agent Instruction System & Self-Improvement (Topic 12 — COMPLETED)

**Versioned instruction sets per agent in database.**

Structure: agent name, version, steps (ordered actions with query templates), fallback strategies, performance stats (success rate, avg confidence, avg time).

Self-improvement loop:
1. Agent follows documented steps
2. Discovers new method → logs it (method, source, result, confidence)
3. Upgrader reviews logs weekly → aggregates stats
4. If method works 90%+ across 100+ runs → proposes new instruction step
5. Human approves → new version created, old kept for rollback
6. A/B test new vs old (50/50 split, 1 week) → winner promoted

System gets measurably better weekly with human oversight preventing bad changes.

---

## 5. OPEN QUESTIONS
- Real-world model testing with OpenRouter
- Legal/compliance (GDPR, DPDP Act, CAN-SPAM)
- Infrastructure hosting (cloud provider, region)
- Timeline / phases
- Investor pitch
- Pricing details (credit bundles, tiers)
- LinkedIn data without ToS violation
- Domain warmup / email deliverability
- SOC 2 / security compliance
- Multi-tenancy architecture
- Crawling infrastructure (proxies, rate limits, anti-bot)
- Search API choice/budget

---

## 6. DISCUSSION LOG

### Session 1 — April 26, 2026
- Researched Clay.com exhaustively
- Discussed boss's vision: CDN → lead gen → enrichment tool
- Confirmed: OpenRouter, multi-agent, own crawlers, conversational AI interface
- **Topic 1 COMPLETED:** Data types (5 categories, MVP prioritized)
- **Topic 2 COMPLETED:** Multi-agent design (8 agents + Task Manager + instruction system)
- **Topic 3 COMPLETED:** Model selection (large/medium/small/code per agent, config-based, A/B testable)
- **Topic 4 COMPLETED:** Data enrichment tools (8 tools, all self-built, $0 external cost, DDG for search)
- **Topic 5 COMPLETED:** Confidence scoring (rule-based 0-100, source-quality driven, color-coded UI)
- **Topic 6 COMPLETED:** Table UI + Chat Panel (Next.js + TanStack Table, WebSocket progress, drag-drop upload)
- **Topic 7 COMPLETED:** Pricing (single credit type, Free/Starter $49/Growth $149/Enterprise custom)
- **Topic 8 COMPLETED:** Database strategy (PostgreSQL, shared cache = moat, freshness rules)
- **Topic 9 COMPLETED:** Email verification API (standalone, MX→catch-all→SMTP→best pick, rate limited)
- **Topic 10 COMPLETED:** Pain signal engine (performance/security/SEO/accessibility/best practices, relevance tags)
- **Topic 11 COMPLETED:** Task Manager (Bull/Redis, batches 20-50, parallel independent agents, retry logic)
- **Topic 12 COMPLETED:** Agent instruction system (versioned, self-improving via Upgrader, A/B testable, human approval)
- **ALL TOPICS COMPLETED — Ready for final architecture document**

### Session 2 — May 1, 2026 (BUILD PHASE STARTED)
- Created CLAUDE.md with full project rules, structure, safety rules, schemas
- Tech stack finalized: Python (FastAPI) backend + Next.js frontend
- Adopted two-AI methodology: Claude Chat (architect/reviewer) + Claude Code (builder)

**Sprint 1 — Foundation (COMPLETED)**

| Task | What Was Built | Tests | Status |
|---|---|---|---|
| S1T1: Project Skeleton | Repo structure, FastAPI app, config.py (Pydantic Settings), docker-compose (PG16+Redis7), structlog logging, health endpoints | 4 | ✅ |
| S1T2: Database Models | 8 SQLAlchemy 2.0 models (users, companies, people, search_cache, enrichment_logs, agent_instructions, tech_signatures, credit_transactions), TimestampMixin, Alembic init + first migration applied | 15 | ✅ |
| S1T3: Schemas + DB Session | Pydantic schemas (AgentTask, AgentResult, MCPToolCall/Response, ConfidenceScore, EnrichmentRequest/Progress, PaginatedResponse[T]), async DB session (get_db_session with commit/rollback), dispose_engine in lifespan, .gitignore fix for migrations | 46 | ✅ |

**Running test count: 46 (all passing)**
**Architecture violations found: 0**
**Next: Sprint 2 — MCP Tool Layer (Web Crawler + DDG Search)**

**Sprint 2 — MCP Tool Layer (COMPLETED)**

| Task | What Was Built | Tests | Status |
|---|---|---|---|
| S2T1: MCP Base + Registry + DB Cache | BaseMCPServer ABC (execute/_execute split, bulletproof error wrapping, timing, logging), MCPServerRegistry (register/get/call, duplicate rejection), DBCacheMCPServer (6 actions, freshness logic: fresh/stale/expired, self-contained sessions) | 67 | ✅ |
| S2T2: Web Crawler | WebCrawlerMCPServer — light mode (httpx), heavy mode (Playwright headless), auto-detect (5 heuristics), content extraction (regex-only, no BS4), UA rotation (6 strings), lazy Playwright import, unconditional browser teardown | 85 | ✅ |
| S2T3: DDG Search | DDGSearchMCPServer — cache-first via db_cache registry call, SearchProvider ABC + DDGSearchProvider (href→url, body→snippet mapping), sliding-window rate limiter (deque + asyncio.Lock), SHA256 query hashing, non-fatal cache store, asyncio.to_thread for sync library | 96 | ✅ |

**Running test count: 96 (all passing)**
**Architecture violations found: 0**
**Next: Sprint 3 — DNS/MX + Tech Signatures + Email Verifier MCP Servers**

**Sprint 3 — Remaining MCP Tools (COMPLETED)**

| Task | What Was Built | Tests | Status |
|---|---|---|---|
| S3T1: DNS/MX Lookup | DNSMXLookupMCPServer — parallel asyncio.gather for 5 record types, per-type fault tolerance, hostname normalization, provider inference (email/hosting/DNS) with pattern tables, Cloudflare A+NS cross-check | 110 | ✅ |
| S3T2: Tech Signatures | TechSignaturesMCPServer — 78-tech JSON signature database (13 categories), load-time Pydantic validation, pre-lowercased patterns, substring matching across 7 signature types, multi-signature confidence boost (+5 cap 99), sorted output | 122 | ✅ |
| S3T3: Email Verifier | EmailVerifierMCPServer — name parsing (prefix/suffix strip, hyphen variants, compound surnames), 8-pattern email generation, MX lookup via registry, UUID catch-all probe, raw asyncio SMTP with multi-line response handling, partial results discarded, confidence scoring (88/55/50/35/0) | 135 | ✅ |

**MCP Tool Layer COMPLETE — All 6 core tools built and tested**
**Running test count: 135 (all passing)**
**Architecture violations found: 0**
**Next: Sprint 4 — AI Agent Core (OpenRouter + Manager + Task Manager + Workers)**

**Sprint 4 — AI Agent Core (COMPLETED)**

| Task | What Was Built | Tests | Status |
|---|---|---|---|
| S4T1: OpenRouter + BaseAgent | OpenRouterClient (chat completion, tool calling, format_tools, rate limit handling), LLM response schemas, BaseAgent ABC (tool-calling loop with max_iterations, rate-limit retry, method_log accumulation, token tracking) | 149 | ✅ |
| S4T2: People Finder + Email Agent | PeopleFinderAgent (db_cache→DDG→web_crawl→LinkedIn flow, confidence heuristic by source), EmailAgent (verify_emails tool wrapper, hallucination defence via verification_status check, confidence clamping) | 158 | ✅ |
| S4T3: Manager + EnrichmentService | ManagerAgent (execute override, NLP→JSON plan, clarification handling), EnrichmentService (plan→per-lead sequential execution, dependency gating, narrow injection people_finder→email_agent, status aggregation) | 166 | ✅ |

**Sprint 5 — Frontend + API MVP (COMPLETED)**

| Task | What Was Built | Tests | Status |
|---|---|---|---|
| S5T1: API Endpoints | REST routes (uploads, enrichment/start, enrichment/results, chat, health), UploadService (CSV/XLSX parsing, BOM-aware, delimiter sniffing, column auto-detection), in-memory upload store, column mapping override | 182 | ✅ |
| S5T2: Frontend Shell | Next.js 15 + TanStack Table + Zustand + Tailwind dark theme. Design system enforced at config level (no shadows, radius capped 12px, custom color palette). TopNav, FileUpload, DataTable with confidence dots, EnrichButton, StatusBar | Build ✅ | ✅ |
| S5T3: Chat Panel + Integration | ChatPanel (always visible), ChatMessage (4 roles), ThinkingIndicator, handleEnrichmentRequest shared coordination, EnrichButton rewired through shared handler. Full E2E flow: upload→chat→enrich→table updates | Build ✅ | ✅ |

**🎯 MVP COMPLETE — Product is demoable end-to-end**
**Running test count: 182 (all passing) + frontend build clean**
**Architecture violations found: 0**
**Next: Sprint 6-8 — Advanced agents, quality system, production readiness**
