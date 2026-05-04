# CLAUDE.md — Flash Enrichment Project Rules

> Claude Code reads this file before every task. Follow ALL rules. No exceptions.

---

## Project Overview

**Flash Enrichment** is a B2B data enrichment SaaS platform. Users upload leads (CSV/Excel), interact with an AI chat panel in natural language, and receive enriched data — contact details, company intelligence, tech stack analysis, and personalized product-fit outreach angles — powered by a multi-agent AI system using the public internet as its data source.

- **Owner:** Manthan (DevOps Engineer, primary builder)
- **Owner cannot deeply review code logic** — Claude is the sole code reviewer. Write clean, readable, well-documented code.
- **No funding.** Zero external API costs for MVP. Everything self-built.

---

## Architecture Rules

### Pattern: Modular Monolith (Python backend) + Separate Frontend (Next.js)

```
flash-enrichment/
├── backend/          ← Python (FastAPI) — ALL business logic lives here
├── frontend/         ← Next.js (React/TypeScript) — UI only, calls backend API
├── docker-compose.yml
├── CLAUDE.md
└── README.md
```

### Hard Rules

- **NEVER** create a new top-level directory without asking first.
- **NEVER** add patterns that contradict this architecture (no Express, no Django, no Flask).
- **NEVER** modify files outside the current task scope.
- **NEVER** put business logic in the frontend. Frontend calls backend API only.
- **NEVER** hardcode model names, API keys, URLs, or credentials anywhere. Config or env vars only.
- **EVERY tool** the AI agents use MUST be exposed as an MCP server. No direct function calls from agents to tools.
- **Backend and frontend are separate deployables.** They communicate via REST API + WebSocket only.
- **All inter-agent communication is JSON.** Only the Manager Agent produces natural language (for the user).

### Key Constraints

- Zero paid/free-trial external APIs for MVP. DDG for search, own SMTP for email verification.
- OpenRouter for LLM access (pay-per-token via API). Model assignments in config, never hardcoded.
- PostgreSQL for primary database. Redis for queue (Bull equivalent) and hot cache.
- Every enrichment result cached in shared database (builds proprietary data moat over time).

---

## Tech Stack

### Backend (Python)

| Component | Technology | Purpose |
|---|---|---|
| Framework | **FastAPI** | REST API + WebSocket server |
| Python version | **3.11+** | Required for modern async features |
| ORM | **SQLAlchemy 2.0** + **Alembic** | Database access + migrations |
| Database | **PostgreSQL 16** | Primary data store |
| Queue | **Celery** + **Redis** | Task queue (replaces Bull — Python equivalent) |
| Cache | **Redis** | Search cache, hot data cache |
| HTTP Client | **httpx** | Async HTTP requests with timeout support |
| Headless Browser | **Playwright** (async) | Heavy-mode web crawling for JS-rendered pages |
| Search | **duckduckgo_search** | Web search (unofficial DDG library) |
| DNS | **dnspython** | MX, A, CNAME, NS, TXT record lookups |
| SMTP | **aiosmtplib** or stdlib **smtplib** | Email verification (SMTP RCPT TO checks) |
| LLM Client | **httpx** (direct OpenRouter API) | LLM calls via OpenRouter — no SDK wrapper |
| Validation | **Pydantic v2** | Request/response validation, data models |
| Testing | **pytest** + **pytest-asyncio** | All tests |
| Mocking | **pytest-mock** + **respx** | Mock HTTP calls and external services |
| Environment | **python-dotenv** | Environment variable loading |
| Logging | **structlog** | Structured JSON logging |
| CSV/Excel | **pandas** or **openpyxl** | File parsing (CSV + XLSX) |

### Frontend (Next.js)

| Component | Technology | Purpose |
|---|---|---|
| Framework | **Next.js 14+** (App Router) | React frontend |
| Language | **TypeScript** | Type safety |
| Table | **TanStack Table v8** | Data table with sorting, filtering, virtual scroll |
| Styling | **Tailwind CSS** | Utility-first CSS |
| State | **Zustand** | Client state management |
| WebSocket | **socket.io-client** or native WebSocket | Real-time progress updates |
| File parsing | **Papa Parse** (CSV) + **SheetJS** (Excel) | Client-side file parsing before upload |
| HTTP | **fetch** (native) or **ky** | API calls to backend |

---

## Project Structure

```
flash-enrichment/
├── CLAUDE.md                          ← THIS FILE — project rules
├── README.md                          ← Setup + run instructions
├── docker-compose.yml                 ← PostgreSQL + Redis for local dev
├── .env.example                       ← All required env vars with comments
│
├── backend/
│   ├── pyproject.toml                 ← Python dependencies (use poetry or pip)
│   ├── alembic.ini                    ← Alembic migration config
│   ├── alembic/
│   │   └── versions/                  ← Migration files
│   │
│   ├── src/
│   │   ├── __init__.py
│   │   ├── main.py                    ← FastAPI app entry point
│   │   ├── config.py                  ← Settings loaded from env vars (Pydantic BaseSettings)
│   │   ├── dependencies.py            ← FastAPI dependency injection (db session, current user, etc.)
│   │   │
│   │   ├── api/                       ← API route handlers
│   │   │   ├── __init__.py
│   │   │   ├── router.py             ← Main router that includes all sub-routers
│   │   │   ├── auth.py               ← Login, register, token refresh
│   │   │   ├── uploads.py            ← CSV/Excel upload + parsing
│   │   │   ├── enrichment.py         ← Trigger enrichment, get status, get results
│   │   │   ├── chat.py               ← Chat message endpoint (or WebSocket handler)
│   │   │   ├── credits.py            ← Balance, transactions, top-up
│   │   │   ├── admin.py              ← Instruction management, Upgrader proposals
│   │   │   └── health.py             ← Health check endpoint
│   │   │
│   │   ├── models/                    ← SQLAlchemy ORM models
│   │   │   ├── __init__.py
│   │   │   ├── user.py               ← User model
│   │   │   ├── company.py            ← Company model (domain PK)
│   │   │   ├── person.py             ← Person model (FK → company)
│   │   │   ├── search_cache.py       ← Search result cache
│   │   │   ├── enrichment_log.py     ← Enrichment audit log
│   │   │   ├── agent_instruction.py  ← Versioned agent instructions
│   │   │   ├── tech_signature.py     ← Tech detection signatures
│   │   │   ├── credit_transaction.py ← Credit ledger
│   │   │   └── base.py              ← SQLAlchemy declarative base
│   │   │
│   │   ├── schemas/                   ← Pydantic request/response schemas
│   │   │   ├── __init__.py
│   │   │   ├── auth.py
│   │   │   ├── upload.py
│   │   │   ├── enrichment.py
│   │   │   ├── agent.py              ← Task/result JSON schemas for agent communication
│   │   │   └── common.py             ← Shared schemas (confidence, pagination, etc.)
│   │   │
│   │   ├── services/                  ← Business logic layer (called by API routes)
│   │   │   ├── __init__.py
│   │   │   ├── auth_service.py
│   │   │   ├── upload_service.py
│   │   │   ├── enrichment_service.py ← Orchestrates enrichment flow
│   │   │   ├── credit_service.py
│   │   │   └── cache_service.py      ← DB cache lookup/store with freshness rules
│   │   │
│   │   ├── agents/                    ← AI agent implementations
│   │   │   ├── __init__.py
│   │   │   ├── base_agent.py         ← Abstract base: system_prompt, model_id, tool_loop, JSON parsing
│   │   │   ├── manager_agent.py      ← NLP ↔ JSON routing, user-facing
│   │   │   ├── people_finder.py      ← Finds contacts by role
│   │   │   ├── email_agent.py        ← Email pattern gen + verification
│   │   │   ├── tech_stack_agent.py   ← Orchestrates tech detection
│   │   │   ├── company_intel_agent.py ← Firmographic extraction
│   │   │   ├── product_fit_agent.py  ← Outreach angle generation (DIFFERENTIATOR)
│   │   │   ├── verifier_agent.py     ← Cross-checks for hallucination
│   │   │   └── upgrader_agent.py     ← Background log reviewer
│   │   │
│   │   ├── mcp_servers/               ← MCP tool servers (agents call these)
│   │   │   ├── __init__.py
│   │   │   ├── base_mcp_server.py    ← Abstract base: name, schema, execute(), logging
│   │   │   ├── registry.py           ← Discovers and registers all MCP servers
│   │   │   ├── web_crawler.py        ← Light (httpx) + Heavy (Playwright) + auto-detect
│   │   │   ├── ddg_search.py         ← DuckDuckGo search + caching layer
│   │   │   ├── dns_mx_lookup.py      ← DNS/MX/A/CNAME/NS/TXT lookups
│   │   │   ├── tech_signatures.py    ← Pattern matching against signature DB
│   │   │   ├── email_verifier.py     ← Pattern gen + MX + catch-all + SMTP verification
│   │   │   ├── db_cache.py           ← Database cache lookup/store (freshness rules)
│   │   │   ├── pain_analyzer.py      ← Website performance/security/SEO checks (Phase 2)
│   │   │   └── job_scraper.py        ← Careers page scraper (Phase 2)
│   │   │
│   │   ├── task_manager/              ← Queue, batching, parallelization (code, NOT AI)
│   │   │   ├── __init__.py
│   │   │   ├── queue.py              ← Celery task definitions
│   │   │   ├── batch_splitter.py     ← Splits N leads into batches of 20-50
│   │   │   ├── rate_limiter.py       ← Global rate limits (DDG 20/min, SMTP 5/min, etc.)
│   │   │   ├── progress_tracker.py   ← Per-lead, per-batch status tracking
│   │   │   └── retry_handler.py      ← Retry policy (30s → 5min → fail)
│   │   │
│   │   ├── confidence/                ← Confidence scoring engine
│   │   │   ├── __init__.py
│   │   │   ├── engine.py             ← Rule-based 0-100 scoring
│   │   │   └── rules.py             ← Source quality → score mapping
│   │   │
│   │   ├── llm/                       ← OpenRouter LLM client
│   │   │   ├── __init__.py
│   │   │   ├── client.py             ← OpenRouter API calls (chat completion, tool calling)
│   │   │   └── models.py            ← Model config: agent → model_id mapping
│   │   │
│   │   └── data/                      ← Static data files
│   │       └── tech_signatures.json  ← Technology detection patterns (50-100 tools)
│   │
│   └── tests/
│       ├── conftest.py               ← Shared fixtures (test DB, test client, mocks)
│       ├── test_mcp_servers/
│       │   ├── test_web_crawler.py
│       │   ├── test_ddg_search.py
│       │   ├── test_dns_mx.py
│       │   ├── test_tech_signatures.py
│       │   ├── test_email_verifier.py
│       │   └── test_db_cache.py
│       ├── test_agents/
│       │   ├── test_manager.py
│       │   ├── test_people_finder.py
│       │   └── test_email_agent.py
│       ├── test_services/
│       │   ├── test_credit_service.py
│       │   ├── test_cache_service.py
│       │   └── test_enrichment_service.py
│       ├── test_api/
│       │   ├── test_auth.py
│       │   ├── test_uploads.py
│       │   └── test_enrichment.py
│       └── test_confidence/
│           └── test_engine.py
│
└── frontend/
    ├── package.json
    ├── tsconfig.json
    ├── tailwind.config.ts
    ├── next.config.js
    │
    ├── src/
    │   ├── app/
    │   │   ├── layout.tsx            ← Root layout
    │   │   ├── page.tsx              ← Landing / dashboard
    │   │   ├── login/page.tsx
    │   │   ├── register/page.tsx
    │   │   └── dashboard/
    │   │       └── page.tsx          ← Main app: table + chat panel
    │   │
    │   ├── components/
    │   │   ├── DataTable.tsx         ← TanStack Table wrapper
    │   │   ├── ChatPanel.tsx         ← AI chat sidebar
    │   │   ├── FileUpload.tsx        ← Drag-drop + file picker
    │   │   ├── ConfidenceDot.tsx     ← Color-coded confidence indicator
    │   │   ├── CellDetail.tsx        ← Popover: confidence, source, method
    │   │   └── ProgressBar.tsx       ← Enrichment progress indicator
    │   │
    │   ├── lib/
    │   │   ├── api.ts               ← Backend API client functions
    │   │   ├── websocket.ts         ← WebSocket connection manager
    │   │   └── types.ts             ← TypeScript types matching backend schemas
    │   │
    │   └── stores/
    │       ├── tableStore.ts        ← Zustand: table data, columns, enrichment state
    │       ├── chatStore.ts         ← Zustand: chat messages, conversation history
    │       └── userStore.ts         ← Zustand: auth state, credits, product description
    │
    └── tests/                        ← Frontend tests (optional for MVP, nice to have)
```

---

## Code Safety Rules

### ALWAYS

1. **ALL HTTP requests MUST have timeouts.** `httpx.AsyncClient(timeout=10.0)` — never leave default (infinite).
2. **ALL external operations wrapped in try/except.** Network calls, DNS queries, SMTP, file I/O, LLM calls — all must handle failures.
3. **Catch SPECIFIC exceptions.** Never bare `except:` or `except Exception:` unless re-raising. Catch `httpx.TimeoutException`, `smtplib.SMTPException`, `dns.resolver.NXDOMAIN`, etc.
4. **Log errors with context.** Use structlog. Include: what operation, what input, what error. `logger.error("smtp_verification_failed", domain=domain, error=str(e))`.
5. **Return consistent types.** A function returns `Optional[Person]` or raises — never sometimes a dict, sometimes None, sometimes a string.
6. **Use Pydantic models for ALL data crossing boundaries.** API requests/responses, agent task/result payloads, MCP server inputs/outputs — all validated by Pydantic.
7. **Use async throughout the backend.** FastAPI is async. httpx is async. Playwright is async. SQLAlchemy 2.0 supports async. Don't mix sync and async.
8. **Config in environment variables or config.py.** Never hardcode URLs, model names, rate limits, timeouts, batch sizes, or credentials in source code.

### NEVER

1. **NEVER silently swallow errors.** If you catch, you must log AND either retry, propagate, or return an explicit failure.
2. **NEVER hardcode credentials, API keys, IPs, or URLs.** Always from `config.py` → env vars.
3. **NEVER use `time.sleep()` in async code.** Use `asyncio.sleep()`.
4. **NEVER return different types from the same function.** Pick one return type and stick to it.
5. **NEVER put business logic in API route handlers.** Routes call services. Services call agents/MCP servers. Routes are thin.
6. **NEVER let agents call tool functions directly.** Agents call MCP servers via the MCP client interface. This is an architecture rule.
7. **NEVER modify the tech_signatures.json manually during runtime.** It's loaded at startup. Changes go through the Upgrader → human approval flow.
8. **NEVER commit .env files.** Only .env.example with placeholder values.

---

## Development Workflow

Claude Code MUST follow this workflow for every task:

### 1. PLAN
State what you will build:
- Files to create (with full paths)
- Files to modify (what changes)
- Files NOT touched
- Dependencies needed (pip packages)
- Database migrations needed (yes/no)
**Wait for confirmation before building.**

### 2. BUILD
- Small chunks. One function or one module at a time.
- Write the code.
- Add type hints to every function signature.
- Add docstrings to every public function.

### 3. TEST
- Write tests IMMEDIATELY after each function/module.
- Run tests and show results.
- Minimum 3 tests per function: happy path, edge case, error case.

### 4. EXPLAIN
- Explain what the code does after each chunk.
- Note any design decisions or tradeoffs made.

### 5. CONFIRM
- Wait for confirmation before moving to next chunk.

**NEVER skip PLAN. NEVER build multiple things at once. NEVER proceed without approval.**

---

## Architecture Check (Before Writing Code)

Before writing any code, verify:

1. ✅ Does the code go in the correct module? (agents/ vs mcp_servers/ vs services/ vs api/)
2. ✅ Does it follow the MCP pattern? (tools exposed as MCP servers, agents call MCP)
3. ✅ Is config in env vars / config.py, not hardcoded?
4. ✅ No circular imports? (agents → mcp_servers → OK | mcp_servers → agents → NEVER)
5. ✅ Pydantic models for all data boundaries?
6. ✅ Async functions where I/O is involved?

**If any answer is NO → flag it before proceeding. Do NOT build and hope it works.**

---

## Testing Rules

- **Framework:** pytest + pytest-asyncio
- **Every function:** minimum 3 tests (happy path, edge case, error/failure case)
- **External services:** ALWAYS mock. Use `respx` for HTTP mocking, `pytest-mock` for everything else.
- **Database tests:** Use a test database (SQLite in-memory or separate PostgreSQL test DB)
- **ALWAYS run tests and show full results** (pass count, fail count, error details)
- **Test fails → fix the CODE, not the test** (unless the test itself is wrong — explain why)
- **Track test count:** it should only go UP. If it drops, something broke — investigate.

### Test file naming convention:
```
tests/test_mcp_servers/test_web_crawler.py    ← tests for backend/src/mcp_servers/web_crawler.py
tests/test_agents/test_people_finder.py       ← tests for backend/src/agents/people_finder.py
tests/test_services/test_credit_service.py    ← tests for backend/src/services/credit_service.py
```

---

## Debugging Rules

1. **Reproduce the error.** Show full traceback/output.
2. **Explain WHY** in plain English before proposing a fix.
3. **Propose fix** and get confirmation.
4. **Apply fix** and run tests again.
5. **Add a test** that would have caught this bug.
6. **NEVER silently change code** without explaining what changed and why.

---

## Agent-Specific Rules

### MCP Server Pattern (ALL tools must follow this)

```python
# Every MCP server inherits from BaseMCPServer
class WebCrawlerMCPServer(BaseMCPServer):
    name = "web_crawl"
    description = "Fetch and extract content from a URL."
    input_schema = { ... }  # Pydantic model or JSON schema

    async def execute(self, params: WebCrawlInput) -> WebCrawlOutput:
        # Implementation here
        ...
```

- Input and output are ALWAYS Pydantic models.
- `execute()` is ALWAYS async.
- Errors are caught inside execute() and returned as structured error responses, never raised.
- Every call is logged: input, output, duration, errors.

### Agent Pattern (ALL agents must follow this)

```python
# Every agent inherits from BaseAgent
class PeopleFinderAgent(BaseAgent):
    name = "people_finder"
    model_id = config.AGENT_MODELS["people_finder"]  # From config, never hardcoded
    system_prompt = "..."
    tools = ["db_cache", "ddg_search", "web_crawl"]  # MCP server names this agent can call

    async def execute(self, task: AgentTask) -> AgentResult:
        # Tool-calling loop: call LLM → get tool call → execute via MCP → feed back → repeat
        ...
```

- Agents ONLY talk to MCP servers (via registry), never call functions directly.
- Worker agents output JSON only. Manager agent outputs NLP to user + JSON to workers.
- Model ID comes from config. Swappable without code changes.

### Import Direction (STRICT)

```
api/ → services/ → agents/ → mcp_servers/ → models/
                  → task_manager/
                  → confidence/
                  → llm/

✅ api imports services
✅ services import agents
✅ agents import mcp_servers (via registry)
✅ mcp_servers import models

❌ mcp_servers NEVER import agents
❌ agents NEVER import api
❌ models NEVER import anything except base
```

---

## Commands

### Backend Setup
```bash
cd backend
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -e ".[dev]"
```

### Run Backend
```bash
cd backend
uvicorn src.main:app --reload --port 8000
```

### Run Tests
```bash
cd backend
pytest -v
pytest -v tests/test_mcp_servers/  # specific module
pytest -v -k "test_web_crawler"    # specific test
```

### Database Migrations
```bash
cd backend
alembic revision --autogenerate -m "description"
alembic upgrade head
```

### Frontend Setup
```bash
cd frontend
npm install
```

### Run Frontend
```bash
cd frontend
npm run dev  # starts on port 3000
```

### Docker (local dev services)
```bash
docker-compose up -d  # starts PostgreSQL + Redis
docker-compose down   # stops services
```

---

## Configuration Reference

### Required Environment Variables (.env)

```bash
# Database
DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/flash_enrichment
DATABASE_URL_SYNC=postgresql://user:pass@localhost:5432/flash_enrichment  # for Alembic

# Redis
REDIS_URL=redis://localhost:6379/0

# OpenRouter
OPENROUTER_API_KEY=sk-or-...
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1

# Agent Model Assignments (config-based, swappable)
MANAGER_MODEL=qwen/qwen-2.5-72b-instruct
PEOPLE_FINDER_MODEL=qwen/qwen-2.5-14b-instruct
EMAIL_AGENT_MODEL=qwen/qwen-2.5-3b-instruct
TECH_STACK_MODEL=code_only
COMPANY_INTEL_MODEL=qwen/qwen-2.5-14b-instruct
PRODUCT_FIT_MODEL=deepseek/deepseek-chat
VERIFIER_MODEL=mistralai/mistral-large-latest
UPGRADER_MODEL=qwen/qwen-2.5-72b-instruct

# Rate Limits
DDG_SEARCH_MAX_PER_MINUTE=20
CRAWLER_SAME_DOMAIN_DELAY_SECONDS=2
SMTP_MAX_CONNECTIONS_PER_MINUTE=5

# Batch Processing
ENRICHMENT_BATCH_SIZE=30
MAX_CONCURRENT_BATCHES=3

# Cache Freshness (days)
CACHE_CONTACTS_DAYS=30
CACHE_TECH_STACK_DAYS=90
CACHE_FIRMOGRAPHICS_DAYS=180
CACHE_SEARCH_DAYS=14

# Application
SECRET_KEY=change-me-in-production
ENVIRONMENT=development
LOG_LEVEL=DEBUG
```

---

## Data Schemas (Quick Reference)

### Agent Task JSON (Manager → Worker)
```json
{
  "task_id": "t_abc123",
  "agent": "people_finder",
  "action": "find_person",
  "input": {
    "company_name": "Acme Corp",
    "company_domain": "acmecorp.com",
    "target_role": "CTO"
  },
  "instruction_version": 12,
  "priority": "normal"
}
```

### Agent Result JSON (Worker → Manager)
```json
{
  "task_id": "t_abc123",
  "agent": "people_finder",
  "status": "success",
  "data": { "name": "Priya Sharma", "title": "CTO", "linkedin_url": "..." },
  "confidence": 91,
  "confidence_reason": "Found on official team page + DDG search confirms",
  "tokens_used": 843,
  "method_log": ["db_cache:miss", "ddg_search:found", "web_crawl:/team:confirmed"]
}
```

### MCP Server Call (Agent → Tool)
```json
{
  "tool": "ddg_search",
  "params": { "query": "Acme Corp CTO", "max_results": 5 }
}
```

### MCP Server Response (Tool → Agent)
```json
{
  "status": "success",
  "data": { "results": [{"title": "...", "url": "...", "snippet": "..."}] },
  "cached": false,
  "duration_ms": 2340
}
```
