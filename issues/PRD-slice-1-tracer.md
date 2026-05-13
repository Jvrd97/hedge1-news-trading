# PRD: Slice #1 — v1 Tracer Bullet

**Status**: Draft
**Date**: 2026-05-13
**Source**: `/grill-me` session, 2026-05-13
**Related**: `docs/roadmap-v1.md`, `docs/adr/0021-in-process-python-scheduler.md`

## Problem Statement

Архитектура hedge1 полностью спроектирована (20 ADR'ов, C4 контейнеры/компоненты/data flow), но в репо нет ни одной строки кода — только пустые `backend/` и `frontend/` каталоги. Нам нужен первый вертикальный slice, который доказывает что архитектурные контракты (Protocol API между модулями, FSM execution, идемпотентность через UNIQUE, async-stack throughout, two-then-three entrypoints) выдерживают end-to-end и что система может пройти полный путь: новость → LLM-анализ → demo-трейд → видимый результат в дашборде.

## Solution

Тонкий tracer-pipeline через все архитектурные слои на минимальной поверхности: 1 актив (SPY), 1 source новостей (GDELT), 1 Strong LLM (GPT-4o), Qwen filter (qwen2.5:3b через Ollama), limit-order execution на Capital.com demo с TP/SL заданными LLM, dashboard на React+shadcn. Каждый модуль (`news`, `analysis`, `risk`-stub, `portfolio`, `execution`, `dashboard`, `orchestrator`, `scheduler`) присутствует в slice #1 хотя бы минимально, чтобы Protocol-API контракты были провалидированы. Откладываются: Qdrant similarity, OHLC market context, Telegram notifier, WS close-event listener, multi-asset, multi-source, real risk module, live trading.

## User Stories

- As a solo dev, I want to run `docker compose up -d` and have the full stack come online with no host-side configuration, so that I can iterate fast without remembering crontab steps.
- As a solo dev, I want `docker compose run --rm hedge1-cli hourly-chain` to execute one full pipeline tick manually, so that I can debug without waiting an hour.
- As a solo dev, I want `hedge1-scheduler` container to fire the pipeline automatically every hour at :00, so that the system breathes without manual intervention.
- As a solo dev, I want every news item fetched from GDELT to be persisted in the `news` table with SHA-256 URL deduplication, so that re-runs never double-insert.
- As a solo dev, I want Qwen to filter out irrelevant news before they reach GPT-4o, so that LLM cost stays bounded.
- As a solo dev, I want GPT-4o to return TradeSignal JSON validated against a strict json_schema, so that downstream parsing is type-safe.
- As a solo dev, I want LLM-returned numeric fields (`confidence`, `entry_offset_pct`, `take_profit_pct`, `stop_loss_pct`) to be clamped to safe ranges with a WARN log on out-of-range, so that an LLM hallucination cannot blow up the demo account.
- As a solo dev, I want `analysis` to log every LLM call to `llm_calls` with cost in USD, so that ADR-0015 cost cap accounting is possible from day one.
- As a solo dev, I want the daily LLM spend to be capped (`DAILY_LLM_BUDGET_USD`), so that runaway cost is impossible.
- As a solo dev, I want `risk.evaluate` (stub) to refuse new intents on an asset where a PENDING or SENT trade already exists, so that limit-order retries don't double-expose.
- As a solo dev, I want every order placement to use `client_request_id = trade_intents.id` (UUID) as Capital.com idempotency key, so that retries are safe.
- As a solo dev, I want `execution.execute` to write a `trades` row immediately as PENDING, transition to SENT after the order is placed, and to CONFIRMED after Capital.com confirms with `broker_order_id`, so that FSM state is always recoverable from DB.
- As a solo dev, I want position size to scale with LLM confidence (`size_pct = MAX_POSITION_PCT * confidence`), so that low-confidence signals get smaller exposure.
- As a solo dev, I want `portfolio.sync_from_broker` to fetch `/accounts` from Capital.com and upsert an `account_snapshots` row every cron tick, so that account state in DB never drifts from broker.
- As a solo dev, I want the dashboard to show three pages (`/signals`, `/trades`, `/account`) in dark theme with auto-refresh every 30s, so that I can watch the system without manual reload.
- As a solo dev, I want all errors to flow to structured JSON stdout logs per ADR-0016 with no `errors` table, so that observability is one-channel and Docker-native.
- As a solo dev, I want `pytest --cov-fail-under=70` to be the merge gate, so that test coverage never regresses below acceptable.
- As a solo dev, I want `mypy --strict` and `ruff` clean on every commit, so that type safety holds and style is uniform.

## Acceptance Criteria

- [ ] `docker compose up -d --build` brings up `postgres`, `ollama`, `hedge1-web`, `hedge1-scheduler` — all `healthy` within 60s
- [ ] `docker compose run --rm hedge1-cli alembic upgrade head` applies all migrations from a fresh DB without error
- [ ] Qwen 2.5:3b-instruct model is present in Ollama (auto-pull on first run or via documented `ollama pull` step)
- [ ] `docker compose run --rm hedge1-cli hourly-chain` completes one full pipeline tick without uncaught exceptions
- [ ] After one successful tick: `news` table has 0..N rows (depends on GDELT response), `llm_calls` table has ≥1 row (Qwen call), `signals` has 0..N rows, `trade_intents` has 0..N rows, `trades` has 0..N rows (matching `trade_intents` count), `account_snapshots` has exactly 1 new row
- [ ] If `direction != NONE` was generated: corresponding `trades.broker_order_id` is non-null after CONFIRMED transition, and the position is visible in Capital.com demo UI with TP/SL set
- [ ] Re-running `hourly-chain` immediately produces no duplicate `trade_intents` for the same asset (skip-if-pending logic works)
- [ ] Browser at `http://localhost:8000` (or configured frontend dev port) shows three dashboard pages with dark theme; tables populate from API
- [ ] After 1 hour, `docker compose logs hedge1-scheduler` shows automatic tick at `:00` of the next hour
- [ ] `cd backend && uv run pytest --cov-fail-under=70` — all tests green, coverage gate satisfied
- [ ] `cd backend && uv run mypy --strict src/` — clean
- [ ] `cd backend && uv run ruff check src/ tests/` — clean
- [ ] `cd frontend && pnpm tsc --noEmit && pnpm lint` — clean
- [ ] README in repo root contains a 5-step quickstart (`clone → .env → compose up → migrate → smoke test`)
- [ ] ADR-0021 (in-process scheduler) and ADR-0022 (frontend stack) are present in `docs/adr/`

## Module Map (для AI-friendly архитектуры)

**Existing files (greenfield — only docs):**
- `docs/architecture/` and `docs/adr/` already exist with full design
- `backend/` and `frontend/` exist as empty directories

**New modules — backend:**

- `backend/pyproject.toml` — uv-managed, Python 3.12+, deps: fastapi, uvicorn, sqlalchemy[asyncio], asyncpg, alembic, httpx, pydantic, typer, croniter, openai, python-json-logger, pytest, pytest-asyncio, pytest-cov, pytest-vcr, testcontainers, mypy, ruff
- `backend/alembic.ini`, `backend/alembic/env.py`, `backend/alembic/versions/0001_initial.py` — initial migration for all slice #1 tables
- `backend/Dockerfile` — single image, three CMD variants
- `backend/src/shared/db/base.py` — async SQLAlchemy session factory, declarative base
- `backend/src/shared/clients/capital_com/client.py` — async REST client (login, get_account, get_quote, place_order with TP/SL, get_market_details), httpx.AsyncClient, retry/auth
- `backend/src/shared/logging.py` — structured JSON logger (python-json-logger), no PII
- `backend/src/news/api.py` — `NewsService` Protocol: `fetch_recent() -> list[NewsRow]`
- `backend/src/news/models.py` — `News` table (`id`, `url`, `url_hash UNIQUE`, `title`, `snippet`, `source`, `published_at`, `fetched_at`)
- `backend/src/news/repo.py` — `upsert_news_batch` with `ON CONFLICT (url_hash) DO NOTHING`
- `backend/src/news/services.py` — `fetch_recent` orchestration
- `backend/src/news/adapters/gdelt.py` — GDELT API client, query `"S&P 500" OR "SPY ETF"`, timespan=1h, maxrecords=20
- `backend/src/analysis/api.py` — `AnalysisService` Protocol: `score_and_analyze(news) -> TradeSignal | None`
- `backend/src/analysis/models.py` — `LLMCall` table (`id`, `created_at`, `model`, `decision`, `cost_usd`, `news_id_fk`, `latency_ms`, `prompt_tokens`, `completion_tokens`)
- `backend/src/analysis/services.py` — Qwen filter (threshold 0.6) → GPT-4o, clamp logic, cost cap check before each Strong LLM call
- `backend/src/analysis/adapters/qwen.py` — Ollama HTTP client, `format="json"`, fail-closed on error
- `backend/src/analysis/adapters/openai.py` — OpenAI client with `response_format={"type": "json_schema", ...}`
- `backend/src/analysis/schemas.py` — Pydantic `TradeSignal` with fields `direction: Literal["BUY","SELL","NONE"]`, `confidence`, `entry_offset_pct`, `take_profit_pct`, `stop_loss_pct`, `reasoning`
- `backend/src/risk/api.py` — `RiskService` Protocol: `evaluate(signal) -> TradeIntent | None`
- `backend/src/risk/services.py` — stub returning `None` if `execution.list_open_trades_for_asset(asset)` non-empty (covers PENDING + SENT + FILLED), else builds TradeIntent
- `backend/src/portfolio/api.py` — `PortfolioService` Protocol: `snapshot_account() -> AccountSnapshot`, `sync_from_broker() -> AccountSnapshot`
- `backend/src/portfolio/models.py` — `AccountSnapshot` table (`id`, `created_at`, `cash`, `equity`, `currency`, `raw_payload jsonb`)
- `backend/src/portfolio/services.py` — read Capital.com `/accounts`, upsert snapshot
- `backend/src/execution/api.py` — `ExecutionService` Protocol: `execute(intent) -> Trade`, `list_open_trades() -> list[Trade]`, `list_open_trades_for_asset(asset) -> list[Trade]`
- `backend/src/execution/models.py` — `TradeIntent`, `Trade` tables (Trade has FSM `status: PENDING|SENT|CONFIRMED|FAILED`, `client_request_id UNIQUE`, `broker_order_id` nullable, `entry_price`, `tp_price`, `sl_price`, `size`, `direction`, `asset`, `created_at`, `confirmed_at`, `closed_at`, `closed_price`)
- `backend/src/execution/services.py` — FSM transitions, idempotency check, calls Capital.com client
- `backend/src/execution/asset_mapping.py` — hardcoded `{AssetCode.SPY: "US500"}` (precise epic verified at impl)
- `backend/src/execution/enums.py` — `AssetCode` enum with 6 codes (SPY, BRENT, QQQ, JETS, XLE, VIX)
- `backend/src/orchestrator/services.py` — `run_hourly_chain()`: advisory lock → news.fetch_recent → for each news: analysis.score_and_analyze → if signal: portfolio.sync_from_broker → risk.evaluate → if intent: execution.execute. Per-news exceptions isolated.
- `backend/src/scheduler/main.py` — `croniter("0 * * * *")` + asyncio loop, calls `run_hourly_chain`, logs errors via ADR-0016
- `backend/src/dashboard/api.py` — `DashboardService` Protocol (read-only)
- `backend/src/dashboard/router.py` — FastAPI router: `GET /signals`, `GET /trades`, `GET /account`, `GET /health`
- `backend/src/dashboard/dtos.py` — Pydantic response DTOs (NEVER return ORM models directly per CLAUDE.md)
- `backend/src/web/main.py` — FastAPI app, mounts dashboard router, serves frontend build at `/`
- `backend/src/cli/main.py` — Typer app with `hourly-chain` command
- `backend/tests/unit/` — FSM transitions, clamp logic, price/size calc, URL hash, idempotency
- `backend/tests/integration/` — testcontainers-postgres, VCR cassettes for OpenAI/Ollama/Capital.com
- `backend/tests/.cassettes/` — committed VCR fixtures

**New modules — frontend:**

- `frontend/package.json`, `frontend/pnpm-lock.yaml`, `frontend/tsconfig.json`, `frontend/vite.config.ts` — Vite + TS strict
- `frontend/tailwind.config.ts`, `frontend/postcss.config.cjs` — Tailwind with dark theme defaults
- `frontend/src/main.tsx`, `frontend/src/App.tsx` — React entry, TanStack Query provider
- `frontend/src/api/client.ts` — fetch wrapper typed against backend DTOs
- `frontend/src/api/signals.ts`, `frontend/src/api/trades.ts`, `frontend/src/api/account.ts` — typed query hooks
- `frontend/src/components/ui/` — shadcn-copied components (Table, Card, Badge)
- `frontend/src/pages/SignalsPage.tsx`, `TradesPage.tsx`, `AccountPage.tsx` — table views
- `frontend/Dockerfile` — multi-stage: build → static files served by `hedge1-web` (or separate nginx, decided at impl)

**New infra:**

- `docker-compose.yml` (repo root) — `postgres`, `ollama`, `hedge1-web`, `hedge1-scheduler`. `hedge1-cli` invoked ad-hoc via `docker compose run`.
- `ops/.env.example` — all env vars documented (no secrets committed)
- `README.md` (repo root) — quickstart, env setup, smoke test

**Modified (existing) files:**

- `docs/adr/0010-two-entrypoints.md` — already updated with supersession notice referring to ADR-0021
- `docs/adr/0021-in-process-python-scheduler.md` — already created

**New ADRs to write before merge:**

- `docs/adr/0022-frontend-stack.md` — React+Vite+TS+TanStack Query+Tailwind+shadcn/ui+dark theme. Context, options considered, decision, consequences.

**Test boundaries:**

- Wrap test boundary around each `<module>/api.py` Protocol — modules tested against their Protocol contract
- Mock at: external HTTP boundaries (OpenAI, Ollama, GDELT, Capital.com) via VCR cassettes
- Integration tests use real Postgres via `testcontainers-python`
- No mocking of cross-module calls — let Protocol API enforce contract end-to-end

## Implementation Decisions

**Stack**:
- Python 3.12+, uv (NOT poetry/pip), FastAPI, SQLAlchemy 2.0 async, Alembic, httpx async, Pydantic v2, Typer, croniter, python-json-logger
- React 18, Vite, TypeScript strict, TanStack Query, Tailwind, shadcn/ui (copy-paste), dark theme only
- Postgres 16, Ollama (for Qwen 2.5:3b-instruct)

**Repo layout** (per Q4):
- `backend/src/<module>/{api,services,models,repo,adapters}.py` — module-first per ADR-0002, `src/` lives inside `backend/`
- `frontend/src/...` for React app
- `docs/`, `brain-dumps/`, `issues/`, `docker-compose.yml`, `README.md` at repo root

**Data model (slice #1 tables)**:
- `news` — `id uuid pk`, `url text`, `url_hash char(64) unique`, `title text`, `snippet text`, `source text`, `published_at timestamptz`, `fetched_at timestamptz`
- `llm_calls` — `id uuid pk`, `created_at timestamptz`, `model text`, `decision text`, `cost_usd numeric(10,6)`, `news_id uuid fk`, `latency_ms int`, `prompt_tokens int`, `completion_tokens int`
- `signals` — `id uuid pk`, `news_id uuid fk`, `created_at timestamptz`, `asset text`, `direction text`, `confidence numeric(3,2)`, `entry_offset_pct numeric(5,2)`, `take_profit_pct numeric(5,2)`, `stop_loss_pct numeric(5,2)`, `reasoning text`
- `trade_intents` — `id uuid pk`, `signal_id uuid fk`, `created_at timestamptz`, `asset text`, `direction text`, `size numeric(20,8)`, `limit_price numeric(20,8)`, `tp_price numeric(20,8)`, `sl_price numeric(20,8)`
- `trades` — `id uuid pk`, `intent_id uuid fk`, `client_request_id uuid unique` (= `intent_id`), `broker_order_id text`, `status text` (PENDING/SENT/CONFIRMED/FAILED), `asset text`, `direction text`, `size numeric(20,8)`, `entry_price numeric(20,8)`, `tp_price numeric(20,8)`, `sl_price numeric(20,8)`, `created_at`, `confirmed_at`, `closed_at`, `closed_price`
- `account_snapshots` — `id uuid pk`, `created_at timestamptz`, `cash numeric(20,2)`, `equity numeric(20,2)`, `currency text`, `raw_payload jsonb`
- Partial index for idempotency: `CREATE UNIQUE INDEX trades_active_per_asset ON trades(asset) WHERE status IN ('PENDING','SENT')` — enforces "one active trade per asset"
- All migrations reversible; single Alembic chain per ADR-0017

**LLM calls**:
- Qwen 2.5:3b-instruct via Ollama, `format="json"`, prompt asks for `{"score": 0.0-1.0, "reason": "..."}`, threshold from env `QWEN_RELEVANCE_THRESHOLD=0.6`, fail-closed if Ollama is down or response unparseable
- GPT-4o via OpenAI, `response_format={"type": "json_schema", "schema": TradeSignal.model_json_schema()}`, system prompt explains role + asset list + JSON schema requirements, user prompt is news title + snippet
- Cost cap: before each GPT call, sum `llm_calls.cost_usd` for today (UTC) where `model='gpt-4o'`; if >= `DAILY_LLM_BUDGET_USD`, skip + log WARN + write `llm_calls` row with `decision='budget_exceeded'`, `cost_usd=0`
- Clamp ranges (in `analysis/services.py`): `confidence ∈ [0.0, 1.0]`, `entry_offset_pct ∈ [-1.0, 1.0]`, `take_profit_pct ∈ [0.5, 10.0]`, `stop_loss_pct ∈ [0.5, 5.0]`. Out-of-range clamped + WARN log

**Execution model**:
- Order type: **limit** order
- Direction: BUY and SELL (NONE → skip, no trade_intent)
- Limit price: `current_quote_mid * (1 + entry_offset_pct/100)` where `current_quote_mid` fetched from Capital.com `/markets/{epic}` immediately before placing
- Position size: `(account_equity * MAX_POSITION_PCT/100 * confidence) / current_quote_mid`, rounded to Capital.com min step; if < min size → skip + WARN
- TP/SL: set on the order via Capital.com API. For BUY: `tp = entry * (1 + tp_pct/100)`, `sl = entry * (1 - sl_pct/100)`. For SELL: inverse.
- Trade close: handled by Capital.com (TP/SL hit on broker side); `closed_at` and `closed_price` will be populated in a later slice (#2, WS listener). In slice #1 they remain NULL.
- FSM: row written as `PENDING` before HTTP call → after Capital.com accepts → `SENT` (with `broker_order_id` if available, else after confirm) → after order confirmation → `CONFIRMED`. On HTTP error → `FAILED`. Status transitions one-way (no PENDING from FAILED).
- Idempotency: `client_request_id = trade_intents.id` (UUID) passed to Capital.com. DB enforces `UNIQUE(client_request_id)` on `trades`. Partial unique index `trades_active_per_asset` enforces "no second active trade per asset"
- Idempotency check in risk-stub: `risk.evaluate` returns `None` if `execution.list_open_trades_for_asset(asset)` finds any with status IN (PENDING, SENT, FILLED-where-not-closed)

**Scheduler**:
- `hedge1-scheduler` container — third entrypoint, same image, `command: python -m scheduler.main`
- Schedule: hardcoded `CRON_EXPR = "0 * * * *"` in `scheduler/main.py`
- Implementation: `croniter` + `asyncio.sleep` loop, no APScheduler, no task queue
- Missed tick: skipped, no catch-up
- Replicas: exactly 1, documented in compose
- Restart: `restart: unless-stopped`
- Manual trigger: `docker compose run --rm hedge1-cli hourly-chain` still works (same orchestrator function)

**Logging**:
- Structured JSON via `python-json-logger` to stdout per ADR-0016
- No `errors` table
- Critical errors: would call `notifier.alert(...)` per ADR-0016 — but `notifier/` is out of scope; slice #1 logs at `ERROR` level only
- No PII (per CLAUDE.md): no full URLs of news that may contain personal data, no broker credentials in logs (only request IDs)

**Failure handling**:
- Per-news exception in orchestrator: caught, logged, next news continues — pipeline never aborts due to one bad news
- Capital.com 5xx / timeout: retry 3x with backoff (httpx.AsyncClient retry transport), then mark trade FAILED, log ERROR, return
- OpenAI 5xx / timeout: same retry pattern, then write `llm_calls` row with `decision='openai_error'`, skip this news
- Ollama down: fail-closed (Qwen returns score=0 → news rejected), pipeline silent for the tick, ERROR log
- Postgres advisory lock contention (two scheduler instances somehow): second instance bails immediately with INFO log "another tick in progress"

**Env vars** (`ops/.env.example`):
```
DATABASE_URL=postgresql+asyncpg://hedge1:hedge1@postgres:5432/hedge1
OPENAI_API_KEY=
CAPITAL_COM_API_KEY=
CAPITAL_COM_IDENTIFIER=
CAPITAL_COM_PASSWORD=
CAPITAL_COM_MODE=demo
OLLAMA_URL=http://ollama:11434
QWEN_MODEL=qwen2.5:3b-instruct
QWEN_RELEVANCE_THRESHOLD=0.6
MAX_POSITION_PCT=10.0
DAILY_LLM_BUDGET_USD=5.0
LOG_LEVEL=INFO
GDELT_QUERY=("S&P 500" OR "SPY ETF")
```

## Testing Decisions

- **Unit (fast, all-mocked)**:
  - FSM transitions in `execution/services.py` — every allowed transition + illegal transition raises
  - Clamp logic for all 4 LLM-returned numeric fields with property-based tests (hypothesis preferred but not required for slice #1)
  - Limit-price calculation
  - Position-size calculation including min-step rounding edge cases
  - SHA-256 URL hash determinism
  - TradeSignal Pydantic schema validation (valid/invalid inputs)
  - Idempotency check in risk-stub

- **Integration (testcontainers-postgres + VCR for HTTP)**:
  - Alembic upgrade/downgrade round-trip
  - `news.fetch_recent` with VCR-replayed GDELT response → `news` table populated with dedup
  - `analysis.score_and_analyze` end-to-end with VCR-replayed Ollama + OpenAI → `llm_calls` rows + TradeSignal returned
  - `execution.execute` called twice with same `client_request_id` → exactly one `trades` row (UNIQUE enforcement)
  - `risk.evaluate` skips when active intent exists for asset
  - `orchestrator.run_hourly_chain` happy path: news → signal → trade with all rows written
  - `orchestrator.run_hourly_chain` per-news exception isolation: one bad news doesn't prevent next news from processing
  - `dashboard GET /signals` returns rows in correct DTO shape
  - Postgres advisory lock prevents concurrent runs of `run_hourly_chain`

- **E2E (manual, not in CI)**:
  - `scripts/e2e_smoke.py` invokes `run_hourly_chain` against real OpenAI + real Ollama + real Capital.com demo; documented in README as post-deploy smoke
  - Frontend: manual browser walkthrough across three pages, dark theme, auto-refresh

- **Coverage gate**: `pytest --cov-fail-under=70` blocks merge below 70% on `backend/src/`

- **VCR cassettes**: committed to `backend/tests/.cassettes/`, allow CI to run offline and provide regression detection if upstream contracts shift

- **Test data**: VCR cassettes recorded once against real APIs in dev; fixtures for `news` rows generated by tests; no production data ever in tests

## Out of Scope

Явно НЕ делаем в slice #1:

- Qdrant container, `news_embeddings` collection, `news.find_similar` similarity search (slice #3)
- `market/` module activation, `market.get_recent_ohlc`, `ohlc_cache` table — OHLC context for Strong LLM (slice #4)
- `notifier/` module, Telegram bot, alerts on signal/trade/error (slice #5)
- WebSocket listener in FastAPI for trade-close events, `trade-close-event.md` flow (slice #2) — `closed_at` and `closed_price` stay NULL in slice #1
- Multi-asset trading — only SPY, even though `AssetCode` enum has all 6 codes (slice #7)
- Multi-source news — only GDELT, no NewsAPI/Finnhub/EODHD, no `source_watermarks` table (slice #6)
- Real `risk/` module — only stub with idempotency check; no confidence-aware sizing beyond `MAX_POSITION_PCT * confidence`, no drawdown alerts, no exposure caps (slice #8)
- LLM fallback chain (Claude as alternate Strong LLM) — only OpenAI GPT-4o (slice #9)
- Live trading mode (requires both `CAPITAL_COM_MODE=live` AND `LIVE_TRADING_CONFIRMED=true` per ADR-0018, plus extra safeguards) (slice #10)
- Host crontab — replaced by `hedge1-scheduler` container per ADR-0021
- `snapshot-collector` CLI command — second cron entrypoint, deferred
- `position-sync` CLI command (reconciliation) — explicitly disallowed by ADR-0009
- Theme switcher in dashboard — dark theme only
- Real-time push updates to frontend via WS — polling at 30s suffices for slice #1
- Authentication / multi-user — single-user local home server
- Hot-reload of cron schedule — schedule lives in code, requires redeploy to change

## Open Questions

- **Frontend serving**: does `hedge1-web` serve frontend build static files directly via FastAPI `StaticFiles`, or is `frontend/` built into a separate container served by nginx? Decision deferred to implementation; both options match the architecture, lean toward FastAPI `StaticFiles` for simplicity (one less container).
- **Capital.com epic for SPY**: exact epic string (`US500` vs `SPX500` vs other) must be verified against the demo account at impl time; the `asset_mapping` hardcoded dict is the single source for this.
- **Ollama model auto-pull**: should `docker-compose up` trigger `ollama pull qwen2.5:3b-instruct` automatically, or is it a documented one-time README step? Lean toward init container or entrypoint script; decided at impl.
- **GPT-4o pricing on the date of build**: `DAILY_LLM_BUDGET_USD=5.0` default assumes ~$2.50/1M input tokens and modest news volume; revisit if real cost overshoots in first week of running.
