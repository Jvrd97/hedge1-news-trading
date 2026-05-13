# Data Model

> Entity ownership and access patterns for Hedge1.
> For schema details, see the source models under `src/<module>/models.py`.

## Ownership rules

1. **Each table has exactly one writer module.** No exceptions.
2. **Cross-module reads go through the owner's service API** (Protocol-based), never direct SQL on a foreign table. See [`../adr/0003-strict-module-api.md`](../adr/0003-strict-module-api.md).
3. **Capital.com is the source of truth for account state.** Our `account_snapshots` table caches it. For **open positions**, the operational read source is the local `trades` table (`status=FILLED AND closed_at IS NULL`); the broker is the ultimate authority but is not reconciled on a cron. See [`../adr/0005-capital-com-as-sot.md`](../adr/0005-capital-com-as-sot.md), [`../adr/0020-portfolio-money-only.md`](../adr/0020-portfolio-money-only.md).
4. **All inter-table references are by ID** (UUID for entities created by us, broker-supplied IDs for trades).
5. **Idempotency is enforced through `UNIQUE` constraints**, not application-level locks. See [`../adr/0011-per-step-transactions.md`](../adr/0011-per-step-transactions.md).
6. **No `errors` table.** Errors are structured JSON logs; critical errors trigger `notifier.alert(...)` from the call site. See [`../adr/0016-logs-only-observability.md`](../adr/0016-logs-only-observability.md).

## Tables

| Table | Owner | Writers | Readers (via service API) | Notes |
|---|---|---|---|---|
| `news` | `news/` | only `news/` | `analysis/`, `dashboard/` | Raw + extracted full text. `UNIQUE(content_hash)` for dedupe. |
| `source_watermarks` | `news/` | only `news/` | (internal) | Last successful pull timestamp per news source. Drives `published_after` query parameter. |
| `news_embeddings` (Qdrant) | `news/` | only `news/` | `analysis/` via `news.find_similar()` | Single Qdrant collection. Vector + payload `{news_id, asset, published_at}`. |
| `signals` | `analysis/` | only `analysis/` | `risk/`, `performance/`, `notifier/`, `dashboard/` | One row per LLM signal. Includes NEUTRAL and rejected — every signal tracked. Includes `entry_reference_price`, `qwen_relevance_score`. |
| `llm_calls` | `analysis/` | only `analysis/` | `dashboard/` (cost reporting) | One row per outbound LLM request. Fields: `model`, `purpose` (filter / signal_gen), `prompt_tokens`, `completion_tokens`, `cost_usd`. Drives the hard cap. |
| `trade_intents` | `risk/` | only `risk/` | `execution/`, `dashboard/` | Risk's decision: skip / open / increase / reverse / close, plus `size`, `sl`, `tp`. Status FSM: `PENDING → SENT → CONFIRMED → FILLED \| REJECTED \| FAILED`. `UNIQUE(id)` is the idempotency key passed to the broker as `client_request_id`. |
| `trades` | `execution/` | only `execution/` | `risk/`, `performance/`, `notifier/`, `dashboard/` | Full lifecycle in one mutable row: `opened_at, entry_price, sl, tp, closed_at, exit_price, realized_pnl, close_reason`. Open positions = rows where `status=FILLED AND closed_at IS NULL`. |
| `signal_outcomes` | `performance/` | only `performance/` | `dashboard/` | Long format: 5 rows per signal at horizons `[1H, 4H, 1D, 3D, 7D]`. Fields: `signal_id`, `horizon`, `price_at_horizon`, `pct_change`. |
| `account_snapshots` | `portfolio/` | only `portfolio/` | `risk/`, `dashboard/` | Periodic snapshot of broker account: `equity`, `balance`, `available_margin`, `used_margin`. Used for history and `risk/` sizing decisions. |
| `ohlc_cache` | `market/` | only `market/` | `analysis/`, `performance/` | Daily OHLC + the in-progress current bar (refreshed hourly). One row per `(asset, date)`; current bar mutates until day close. |

## Computed views (no separate table)

- **Open positions** — `execution.list_open_trades()` returns rows from the `trades` table where `status=FILLED AND closed_at IS NULL`. There is no separate `positions` table — this is a deliberate non-decision driven by [`../adr/0005-capital-com-as-sot.md`](../adr/0005-capital-com-as-sot.md). For canonical broker truth, the orchestrator calls `portfolio.sync_from_broker()` before risk evaluation; that refreshes account state where money decisions are made. Closed-event recovery on broker side is handled by the WS listener (see [`../adr/0006-websocket-inside-fastapi.md`](../adr/0006-websocket-inside-fastapi.md)).
- **Account state** — `portfolio.snapshot_account()` returns the latest `account_snapshots` row; `portfolio.sync_from_broker()` forces a fresh fetch via `shared/clients/capital_com`.
- **Pipeline stats** (signals/hour, fill rate, etc.) — `dashboard/` queries the underlying tables through each module's service API. No materialised views in v1.

## ER diagram (high-level)

```mermaid
erDiagram
    news ||--o{ signals : "triggers (1..N)"
    signals ||--o{ trade_intents : "may produce"
    trade_intents ||--o| trades : "may execute as"
    signals ||--|{ signal_outcomes : "tracked at 5 horizons"
    signals ||--o{ llm_calls : "produced by"
    news_embeddings }o--|| news : "indexes"
    ohlc_cache ||--o{ signals : "context for"
    ohlc_cache ||--o{ signal_outcomes : "price at horizon"
    account_snapshots ||--o{ trade_intents : "sizing input"
```

## Idempotency keys

| Operation | Key | Mechanism |
|---|---|---|
| News ingest | `UNIQUE(source, content_hash)` | Drop on conflict, log dedupe metric. |
| Signal generation | `UNIQUE(news_id, asset)` | Same news + same asset is one signal. |
| TradeIntent → Order | `trade_intents.id` (UUID) sent to broker as `client_request_id` (defense-in-depth) AND `status` FSM check before send | See [`../adr/0012-client-side-order-idempotency.md`](../adr/0012-client-side-order-idempotency.md). |
| Snapshot collector | `UNIQUE(signal_id, horizon)` | Re-running a horizon job is a no-op. |
| Hourly chain run | Postgres advisory lock | Only one chain runs at a time. |
| WS trade-close event dedupe | `trades.closed_at IS NOT NULL` check on receipt | Dedupe-on-receive in `web/ws_listener.py`; RA-2b-safe. See [`../adr/0006-websocket-inside-fastapi.md`](../adr/0006-websocket-inside-fastapi.md). |

## Migration discipline

- All migrations live in `alembic/versions/` with naming `NNNN_<module>_<short_desc>.py` (e.g. `0001_news_init.py`). See [`../adr/0017-single-alembic-chain.md`](../adr/0017-single-alembic-chain.md).
- Models live in `src/<module>/models.py`, all inherit from `shared/db/Base`. Alembic autogenerate sees everything.
- An applied migration is **never edited** — write a new one (per `.claude/CLAUDE.md`).
