# Architecture Grilling: Hedge1 Modular Monolith — 2026-05-13

> Status: All 6 phases complete. Ready for `/write-architecture`.

## Domain context

Single-user personal trading system. Hourly batch processes news → generates signals → auto-executes on Capital.com **demo** account. Goal: collect dataset (signal + actual price movement at 1h/4h/1d/3d/7d) AND trade in parallel.

**Asset universe v1:** BRENT, SPY, QQQ, JETS, XLE, VIX (6 instruments).
**Hosting:** local home server, Docker Compose.
**Live trading:** out of v1 scope; v2 via config switch.

## Bounded contexts identified (8)

| # | Context | One-liner |
|---|---|---|
| 1 | News Ingestion | Fetch from sources (GDELT/NewsAPI/...) hourly with watermark, full-text extract, dedupe (URL + semantic via vector store) |
| 2 | News Analysis | Qwen relevance filter → Strong LLM signal generation (direction/horizon/confidence) |
| 3 | Market Data | OHLC + current bar from Capital.com (single source of truth) |
| 4 | Risk & Portfolio | Position sizing, SL/TP, position conflict resolution (ignore/increase/reverse/close) |
| 5 | Execution | Capital.com broker adapter — places orders, tracks fills |
| 6 | Performance Tracking | Forward price snapshots for ALL signals (incl. NEUTRAL & rejected) at 1h/4h/1d/3d/7d |
| 7 | Notification | Telegram bot — every signal + every trade event |
| 8 | Dashboard | Web UI for review/metrics |

## Domain language (ubiquitous)

| Term | Definition |
|---|---|
| News (raw) | Сырая новость из источника |
| Scored News | + qwen_relevance_score per asset |
| Signal | Решение strong LLM: asset, direction (UP/DOWN/NEUTRAL), horizon (1D/3D/7D), confidence |
| TradeIntent | Решение Risk Manager: open/skip/increase/reverse/close + size + SL + TP |
| Position | Открытая позиция на брокере |
| Trade | Order placed → filled → eventually closed |
| Signal Outcome | Snapshot цены через 1h/4h/1d/3d/7d (для всех сигналов) |
| Trade Outcome | Realized P&L |

## Domain invariants

- ВСЕ сигналы трекаются для dataset (incl. NEUTRAL + rejected by Risk).
- LLM не видит портфель; Risk видит сигнал И портфель.
- NEUTRAL логируется, не исполняется.
- Closing — ТОЛЬКО SL/TP на брокере (нет Position Monitor cron).
- Capital.com = единственный источник истины для price + P&L.
- Telegram нотифицирует на каждый signal и каждый trade event.
- News fetch — hourly batch с per-source watermark (`published_after = last_pull_at`).
- Hourly chain: `news fetch → score → analyze → signal → risk → execute → notify`.
- Performance Tracking — отдельные cron jobs (не в hourly chain), trigger'ятся при создании сигнала на +1h/+4h/+1d/+3d/+7d.

## Decisions taken in Phase 1

| Decision | Rationale |
|---|---|
| Single-user, no auth | Личный инструмент. Радикальное упрощение. |
| Full auto-execution от старта | "Полный фарш". Demo account = safety net. |
| Hourly batch | Daily horizons → нет смысла в real-time. |
| Daily OHLC + current bar update раз в час | Granularity достаточна для 1D/3D/7D. |
| LLM упрощён до direction/horizon/confidence | Risk решает size/SL/TP. Чистое разделение responsibilities. |
| Risk Manager — отдельный модуль | LLM stateless, Risk видит portfolio. |
| Position close only via broker SL/TP | Никакого Position Monitor cron. |
| Signal Performance ≠ Trade Performance | Два разных track'a в dataset. |
| Capital.com = source of truth для price | Один источник, цены matching execution. |
| Demo only в v1, live через config switch в v2 | Adapter pattern с самого начала. |
| Qwen — внешний сервис (Ollama/vLLM) через HTTP | Independent restart, LLM Adapter abstraction. |
| Vector store (Qdrant/Chroma) с v1 | Для semantic dedup + similar past signals retrieval. |
| External cron (system/k8s) — НЕ in-process scheduler | Monolith stateless относительно scheduling, CLI commands. |
| Local home server + Docker Compose | Контроль железа важен (Qwen на GPU). |
| Telegram bot для notification | Каждый сигнал + каждая сделка. |

## System Context (C4 L1)

```mermaid
C4Context
    title System Context — Hedge1 (single-user trading system)

    Person(trader, "Trader (you)", "Single user — owns the system, monitors via dashboard and Telegram")

    System(hedge1, "Hedge1", "News-driven signal generation + auto-execution on Capital.com demo")

    System_Ext(news_apis, "News APIs", "GDELT / NewsAPI / Finnhub / EODHD")
    System_Ext(capital, "Capital.com (Demo)", "Broker — price data + order execution + portfolio state")
    System_Ext(strong_llm, "Strong LLM API", "GPT / Claude — signal generation")
    System_Ext(qwen, "Qwen (Ollama/vLLM)", "Local LLM — relevance scoring")
    System_Ext(telegram, "Telegram Bot API", "Notifications channel")

    Rel(trader, hedge1, "Views dashboard, configures asset universe")
    Rel(hedge1, news_apis, "Pulls news hourly with watermark", "HTTPS")
    Rel(hedge1, capital, "Reads OHLC, places orders", "REST")
    Rel(hedge1, strong_llm, "Sends news + price context, gets signal JSON", "HTTPS")
    Rel(hedge1, qwen, "Sends news, gets relevance scores", "HTTP")
    Rel(hedge1, telegram, "Sends notifications on signal/trade events", "HTTPS")
```

## Phase 2 — Module Roster (FINAL)

10 modules + shared/:

| # | Module | Owns | External deps |
|---|---|---|---|
| 1 | `news/` | Raw news, dedupe, source watermarks | News API adapters (GDELT/NewsAPI/...) |
| 2 | `analysis/` | Qwen scoring, Strong LLM signal gen, **Signal entity** | Qwen HTTP, Strong LLM API, Vector store |
| 3 | `market/` | OHLC + current bar cache | Capital.com API (read-only) |
| 4 | `risk/` | Sizing rules, SL/TP calc, position conflict resolution | None (pure logic) |
| 5 | `portfolio/` | **Positions state**, equity tracking, P&L | Capital.com (sync state) |
| 6 | `execution/` | Order placement, fill tracking, **TradeIntent → Trade** | Capital.com API (write) |
| 7 | `performance/` | Signal outcomes (price snapshots @ horizons), Trade outcomes | Reads `market/` |
| 8 | `notifier/` | Telegram push на каждый signal/trade event | Telegram Bot API |
| 9 | `dashboard/` | FastAPI HTTP read API + UI | None (только read другие модули) |
| 10 | `orchestrator/` | Hourly chain coordinator | Calls 1→2→4→6→8 in sequence |

`shared/` — db base, logging, config, common types (`Asset`, `Direction`, `Horizon` enums), exceptions.

## Phase 2 — Decisions (FINAL)

| Decision | Rationale |
|---|---|
| In-process transport = direct function calls via Protocol-based interfaces | Простой, явный, легко тестировать. Cross-cutting events можно добавить позже. |
| One PostgreSQL DB, public schema, all tables together | Single user, дисциплина через code review. Готовы перейти на schemas если нужно. |
| Module-first folder layout (`src/<module>/{api,services,models,repo,adapters}.py`) | Канонический modular monolith. Self-contained модули, готовы к распилу. |
| Two entrypoints: FastAPI web (dashboard) + Typer CLI (cron) | Чёткое разделение read API vs jobs. Cron дёргает CLI. |
| Trading split = 3 модуля (risk/portfolio/execution) | Чистые boundaries, разные deps, разная сложность. |
| News split = 2 модуля (news/analysis) | Разделение I/O от reasoning. |
| Orchestrator = отдельный модуль | Business orchestration не в entrypoint layer. |
| UI split = 2 модуля (notifier/dashboard) | Разные patterns (push/pull), разные deps. |

## C4 Container View

```mermaid
C4Container
    title Container View — Hedge1 Modular Monolith

    Person(trader, "Trader", "You")

    System_Boundary(hedge1, "Hedge1 Monolith") {
        Container(api, "Web (FastAPI)", "Python 3.12 / FastAPI", "Dashboard read API + UI")
        Container(cli, "CLI (Typer)", "Python 3.12 / Typer", "Cron-triggered commands: hourly-chain, snapshot")

        ContainerDb(pg, "PostgreSQL", "Postgres 16", "Single DB, public schema")
        ContainerDb(vec, "Vector Store", "Qdrant", "News embeddings — dedupe + similar past signals")
    }

    System_Ext(news_apis, "News APIs", "GDELT / NewsAPI / Finnhub")
    System_Ext(qwen, "Qwen (Ollama)", "Local LLM service")
    System_Ext(strong_llm, "Strong LLM", "GPT / Claude")
    System_Ext(capital, "Capital.com Demo", "Broker API")
    System_Ext(telegram, "Telegram Bot API", "Notifications")
    System_Ext(cron, "System cron", "Hourly trigger + snapshot triggers")

    Rel(cron, cli, "Runs hourly-chain, snapshot-collector")
    Rel(trader, api, "HTTPS (browser)")
    Rel(trader, telegram, "Receives push")

    Rel(cli, pg, "R/W")
    Rel(cli, vec, "R/W (news embeddings)")
    Rel(api, pg, "R only")

    Rel(cli, news_apis, "Pulls news with watermark")
    Rel(cli, qwen, "Scores relevance")
    Rel(cli, strong_llm, "Generates signal")
    Rel(cli, capital, "OHLC + orders")
    Rel(cli, telegram, "Pushes notifications")
```

## C4 Component View — Hourly Chain

```mermaid
C4Component
    title Component View — Hourly Chain inside Monolith

    Container_Boundary(monolith, "Hedge1 Monolith") {
        Component(orch, "orchestrator", "Coordinates the chain")

        Component(news, "news", "fetch + dedupe + store")
        Component(analysis, "analysis", "Qwen score + Strong LLM signal")
        Component(market, "market", "OHLC + current bar")
        Component(risk, "risk", "TradeIntent generation")
        Component(portfolio, "portfolio", "Positions state")
        Component(execution, "execution", "Capital.com orders")
        Component(notifier, "notifier", "Telegram push")
        Component(performance, "performance", "Signal outcomes (separate cron)")
    }

    Rel(orch, news, "1. fetch_recent()", "Protocol")
    Rel(orch, analysis, "2. score_and_analyze(news_ids)", "Protocol")
    Rel(analysis, market, "Reads current bar + 150 OHLC for context", "Protocol")
    Rel(orch, risk, "3. evaluate(signal) -> TradeIntent | None", "Protocol")
    Rel(risk, portfolio, "Reads current positions + equity", "Protocol")
    Rel(orch, execution, "4. execute(trade_intent) -> Trade", "Protocol")
    Rel(execution, portfolio, "Updates positions on fill", "Protocol")
    Rel(orch, notifier, "5. notify(SignalGenerated, TradeExecuted)", "Protocol")
    Rel(performance, market, "Reads price at +1h/+4h/+1d/+3d/+7d (separate cron)", "Protocol")
```

## Phase 3 — Data Ownership (FINAL)

### Ownership table

| Table | Owner | Writers | Readers (через service API) |
|---|---|---|---|
| `news` | `news/` | only news/ | `analysis/` |
| `source_watermarks` | `news/` | only news/ | (internal) |
| `news_embeddings` (Qdrant) | `news/` | only news/ | `analysis/` (via `news.find_similar()`) |
| `signals` | `analysis/` | only analysis/ | `risk/`, `performance/`, `notifier/`, `dashboard/` |
| `trade_intents` | `risk/` | only risk/ | `execution/`, `dashboard/` |
| `trades` (full lifecycle) | `execution/` | only execution/ | `portfolio/`, `performance/`, `notifier/`, `dashboard/` |
| `signal_outcomes` (long format @ horizons) | `performance/` | only performance/ | `dashboard/` |
| `account_snapshots` | `portfolio/` | only portfolio/ | `risk/`, `dashboard/` |
| `ohlc_cache` | `market/` | only market/ | `analysis/`, `performance/` |
| `llm_calls` | `analysis/` | only analysis/ | `dashboard/` (cost reporting) |

### Phase 3 — Decisions (FINAL)

| Decision | Rationale |
|---|---|
| Capital.com = SoT для positions; наша БД = cache + history | Drift невозможен (single-user, manual ignored). |
| Strict module API: cross-module reads только через services | Готовы к распилу на микросервисы. Boilerplate accepted. |
| `news/` владеет всем vector store (один collection: `news_embeddings`) | analysis/ обращается через `news.find_similar()`. Один owner. |
| Manual broker actions = ignore (no reconciliation cron) | Single-user, договариваемся с собой не вмешиваться. |
| WebSocket close detection через Capital.com WS | Real-time event flow для close events. |
| WS listener = inside FastAPI (startup background task) | 2 entrypoints (web + cli), не 3. Если web restart — gap покрывается hourly sync. |
| TradeClosed fanout = synchronous direct calls (WS handler → execution → notifier + performance) | Consistent с "direct function calls" decision Phase 2. |
| `trades` — single mutable table с lifecycle fields (opened_at, closed_at, exit_price, realized_pnl) | Owned by execution/. portfolio/ и performance/ читают через execution.list_*(). |
| `signal_outcomes` — long format (5 rows per signal @ 1h/4h/1d/3d/7d) | Гибко для analytics, легко добавить horizon. Owned by performance/. |

### Updated C4 Container View (after Phase 3)

```mermaid
C4Container
    title Container View — Hedge1 (after Phase 3 decisions)

    Person(trader, "Trader", "You")

    System_Boundary(hedge1, "Hedge1 Monolith") {
        Container(web, "Web (FastAPI)", "Python 3.12", "Dashboard read API + UI + WebSocket listener (background task)")
        Container(cli, "CLI (Typer)", "Python 3.12", "hourly-chain, snapshot-collector — cron-triggered")

        ContainerDb(pg, "PostgreSQL", "Postgres 16", "news, signals, trade_intents, trades, signal_outcomes, account_snapshots, ohlc_cache")
        ContainerDb(vec, "Qdrant", "Vector store", "news_embeddings — owned by news/")
    }

    System_Ext(news_apis, "News APIs", "GDELT / NewsAPI / ...")
    System_Ext(qwen, "Qwen (Ollama)", "Local LLM")
    System_Ext(strong_llm, "Strong LLM", "GPT / Claude API")
    System_Ext(capital_rest, "Capital.com REST", "OHLC + place orders")
    System_Ext(capital_ws, "Capital.com WS", "Position events stream")
    System_Ext(telegram, "Telegram Bot", "Push notifications")
    System_Ext(cron, "System cron", "Hourly + snapshot triggers")

    Rel(cron, cli, "Runs commands")
    Rel(trader, web, "HTTPS")
    Rel(trader, telegram, "Receives push")

    Rel(cli, pg, "R/W")
    Rel(cli, vec, "R/W")
    Rel(web, pg, "R/W (incl. WS handler updates)")
    Rel(web, vec, "R only (dashboard)")

    Rel(cli, news_apis, "Hourly pull with watermark")
    Rel(cli, qwen, "Score relevance")
    Rel(cli, strong_llm, "Generate signal")
    Rel(cli, capital_rest, "OHLC + place orders")
    Rel(web, capital_ws, "Subscribe to position events")
    Rel(cli, telegram, "Push on signal/trade events")
    Rel(web, telegram, "Push on TradeClosed (from WS handler)")
```

## Phase 4 — Transports & Failure Modes (FINAL)

### Decisions

| Decision | Rationale |
|---|---|
| **Partial failure**: continue (per-news isolation), failed → log to errors table + Telegram alert; no in-tick retry | Robust, не теряем 4 успешных ради 1 failed. LLM flakiness — нормальная вещь. |
| **Transaction boundary**: per-step transactions; idempotency через UNIQUE constraints | LLM call внутри long TX — anti-pattern. Idempotency на уровне writes. |
| **Overlapping cron runs**: Postgres advisory lock в начале chain; concurrent run = no-op | Простой и явный. |
| **Order idempotency**: Capital.com `client_request_id` = `trade_intent.id` (UUID) | Defense via broker-side dedup. **ASSUMPTION TO VALIDATE** (см. Risky Assumptions). |
| **Qwen down**: temporary fallback to cheap remote LLM (e.g., gpt-4o-mini) | Multi-tier filter chain в `analysis/`: Qwen → cheap remote → abort. |
| **Capital.com REST down (order placement)**: retry с exponential backoff (3 attempts), потом FAILED + Telegram alert; no late retry | Рынок уже двинулся — late retry = bad fill. |
| **Capital.com WebSocket disconnect**: auto-reconnect with backoff + on reconnect call `portfolio.sync_from_broker()` to recover gap | Standard pattern. |
| **LLM cost cap**: hard daily/monthly USD cap; превышение → abort tick + Telegram alert | Безопасно от runaway costs (особенно в degraded mode без Qwen). |
| **Rate limits**: per-adapter token bucket + Retry-After honor + circuit breaker | Per-API discipline. |
| **Broker rejection**: разделяем по причине — `MARKET_CLOSED` = retry next tick; `INSUFFICIENT_MARGIN`/`INVALID_SIZE` = log FAILED + alert (Risk bug, не retry) | Different reject reasons → different handling. |
| **Orchestrator**: parallel per-news via `asyncio.gather()` + semaphore for rate-limit safety | Async stack throughout: asyncio + httpx + async SQLAlchemy + async Qdrant. |

## Phase 5 — Cross-cutting (FINAL)

### Decisions

| Decision | Rationale |
|---|---|
| **Secrets**: `.env` file + Pydantic `BaseSettings`; `.env` в `.gitignore`; prod values локально на home server | Single-user, простое решение. Backup secrets вручную. |
| **Observability**: structured JSON logs (loguru/structlog) → file + grep; no metrics, no traces в v1 | Min viable. Hourly cadence — достаточно logs. Sentry/Prometheus добавим если возникнет конкретная боль. |
| **Alembic**: single `alembic/versions/`, file naming convention `NNNN_<module>_<desc>.py` для visual ownership | Один upgrade chain, simple ops. Models в каждом модуле наследуют от `shared/db/Base`. |
| **LLM cost tracking**: отдельная `llm_calls` table (owned by `analysis/`) с `prompt_tokens`, `completion_tokens`, `model`, `cost_usd`, `purpose` (filter/signal_gen) per call | Granular tracking → enforces hard cap, dashboard breakdown по model и purpose. |

## Phase 6 — Trade-offs (FINAL)

### Hardest to change later (lock-in points)

1. **Capital.com as SoT** — смена брокера потребует переписать `portfolio/`, `execution/`, `market/` модули. Adapter pattern смягчает, но не убирает domain semantics lock-in.
2. **Direct function calls vs event bus** — переход на events потом потребует рефакторинга orchestrator + всех cross-module calls. Сейчас это сознательный выбор простоты.

### Explicitly NOT in v1

- **Multi-user / auth** — single-user хардкод. Нет `user_id` в таблицах. Добавление потребует schema migration на всё.
- **Live trading** — только demo. Adapter pattern готов (config switch), но без risk safeguards для реальных денег.
- **ML/statistical signal post-processing** — только raw LLM output. Никаких ensembling/калибровок/confidence reweighting. v2 после накопления dataset.
- **Backtest на исторических данных** — только forward dataset. Нет historical news ingestion.
- **Reconciliation cron** — доверяем hourly sync.
- **Metrics/traces** — только logs.

### Riskiest assumption — VALIDATE FIRST

**Capital.com API supports `client_request_id` (idempotency) AND WebSocket events for position state changes.**

Без этого:
- Меняется failure-mode архитектура (без idempotency — нужен другой механизм dedup)
- Меняется entrypoint topology (без WS — close detection через polling, нужен fast cron)

**Action**: API spike до начала implementation. Прочитать docs Capital.com Trading API + sandbox handshake. Отметить gap в `docs/architecture/risks.md` и подкорректировать ADR-005 (WS inside FastAPI) если нужно.

### Migration path (if v1 succeeds)

Первый module-кандидат на распил в microservice: **`analysis/`**.
- Stateless (read-only inputs, write to signals table only)
- Самая дорогая часть (LLM calls)
- Хорошо изолируется (один Protocol API)
- Может быть отделён за GPU cluster или horizontal scaling
- Требует: контракт через HTTP (FastAPI internal API) или message queue вместо direct call orchestrator → analysis

## Pre-decisions for ADRs (input для `/write-architecture`)

ADR кандидаты, которые должны быть записаны:

| ADR # | Title | Origin |
|---|---|---|
| 0001 | Modular monolith over microservices for v1 | Phase 1 (single-user, simplicity) |
| 0002 | Module-first folder layout (`src/<module>/`) | Phase 2 |
| 0003 | Strict module API via Protocol-based interfaces (no cross-module SQL) | Phase 2 + Phase 3 |
| 0004 | Direct function calls instead of in-process event bus | Phase 2 |
| 0005 | Capital.com as source of truth for positions/account state | Phase 3 |
| 0006 | WebSocket listener inside FastAPI startup background task (vs separate worker process) | Phase 3 |
| 0007 | Single PostgreSQL DB, public schema, ownership through code review | Phase 2 |
| 0008 | `news/` owns the entire vector store (single collection: `news_embeddings`) | Phase 3 |
| 0009 | No reconciliation cron — hourly sync is enough (no manual broker actions) | Phase 3 |
| 0010 | Two entrypoints: FastAPI web (dashboard + WS) and Typer CLI (cron jobs); external system cron | Phase 2 + Phase 3 |
| 0011 | Per-step transactions + idempotency via UNIQUE constraints; no chain-wide TX | Phase 4 |
| 0012 | Order idempotency via Capital.com `client_request_id = trade_intent.id` | Phase 4 |
| 0013 | LLM filter fallback chain: Qwen (local) → cheap remote LLM → abort | Phase 4 |
| 0014 | Async stack throughout (asyncio, httpx, async SQLAlchemy, async Qdrant) with parallel per-news via `asyncio.gather` + semaphore | Phase 4 |
| 0015 | Hard LLM cost cap (daily/monthly USD) with abort + alert | Phase 4 + Phase 5 |
| 0016 | Logs-only observability in v1 (structured JSON via loguru/structlog) | Phase 5 |
| 0017 | Single Alembic versions chain with `NNNN_<module>_<desc>.py` naming | Phase 5 |
| 0018 | Demo-only execution in v1; live via config switch in v2 | Phase 1 (deferred capability) |

## Risky Assumptions Register

| # | Assumption | Status (as of 2026-05-13) | Impact if false | Validation method |
|---|---|---|---|---|
| RA-1 | Capital.com API supports `client_request_id` idempotency for trading operations | ❌ **NOT confirmed** by public docs. Treat as FALSE until support confirms. Implication: client-side idempotency mandatory (UNIQUE on `trade_intents.id` + status state machine + reconciliation). | Order dedup полностью на нашей стороне | Email support; meanwhile assume false |
| RA-2 | Capital.com provides WebSocket for position events (open/close/SL/TP triggers) | ⚠️ **PARTIALLY confirmed**: WS exists for price stream (40 instrument limit). Position event support — NOT documented publicly. Likely needs polling fallback. | Close detection через fast polling cron (5-10 min); ADR-006 split | Sandbox spike + support |
| RA-2b | WS delivery semantics: replay/snapshot, message IDs, acknowledgements | ❓ Unknown — public docs cover prices only | If at-most-once: need persistent buffer + dedupe on receive | Sandbox spike + support |
| RA-3 | Qwen на home-server hardware даёт acceptable latency (<5s per news) и quality | ❓ Unverified | Постоянный fallback на cheap remote LLM (cost ↑) | Local benchmark с реальными новостями |
| RA-4 | News APIs дают достаточно signal-rich новостей по нашим 6 instruments за час | ❓ Unverified | Dataset набирается медленно — расширять source list | Pilot 1 неделя без LLM, считаем news/hour/asset |
| RA-5 | Strong LLM на hourly news даёт хоть какой-то edge | ❓ Unverified — это и есть гипотеза проекта | Вся гипотеза неверна, но валидируется dataset'ом | Build the system, collect, analyze after 4-6 weeks |

### Updated implications (after Capital.com research 2026-05-13)

**ADR-006 (WS inside FastAPI) — split into 6a / 6b:**
- 6a: WS price stream client inside FastAPI background task — for current-bar updates (CONFIRMED viable)
- 6b: Close detection mechanism — **TBD pending support confirmation**:
  - If WS supports trade events → keep current design (in-FastAPI WS handler invokes execution.handle_close)
  - If WS does NOT → add `position-sync` fast cron (5-10 min) running `portfolio.sync_from_broker()` to detect closed positions; remove WS-based close fanout

**ADR-012 (Order idempotency) — reframed:**
- Old: "Use `client_request_id` from `trade_intent.id`; rely on broker dedup"
- New: "Client-side idempotency MANDATORY: UNIQUE constraint on `trade_intents.id`, status state machine (PENDING → SENT → CONFIRMED → FILLED/REJECTED), reconciliation check before send. Pass `client_request_id` as defense-in-depth, but do not rely on server-side dedup."

### Spike actions (BEFORE implementation)

1. **Self-driven test spike** (1-2 дня):
   - Auth: POST /session с API key, получить session token
   - WS connect, подписаться на 5 instruments (BRENT, SPY, QQQ, JETS, XLE — VIX может не быть на demo)
   - Зафиксировать: что приходит в WS messages (только prices? есть ли account/position events?)
   - Test reconnect behavior (kill connection, наблюдать backoff)
   - Test session expiry (сколько живёт session, как renew)
   - REST: place demo order, проверить что приходит в response (order_id? deal_reference? status?)
   - Тестовый close по SL/TP — наблюдать что приходит в WS / что доступно через REST polling

2. **Support email** (parallel, может занять дни):
   - Вопрос 1: Server-side idempotency для trading endpoints (POST /positions, /workingorders) — есть ли deduplication по client request ID или другому header?
   - Вопрос 2: WebSocket — какие event types streamed? Только prices, или также position state changes (open/close/SL/TP triggered)?
   - Вопрос 3: Если WS supports trade events — какие delivery guarantees (at-least-once? exactly-once? replay buffer? message IDs)?
   - Вопрос 4: Recommended pattern для exec confirmation — synchronous REST response достаточно или нужен async confirmation polling?

