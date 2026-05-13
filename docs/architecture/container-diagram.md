# Container Diagram

> C4 Level 2: Hedge1 entrypoints, modules, and data stores.
> For external view, see [`system-context.md`](system-context.md).
> For module internals, see [`component-diagrams/`](component-diagrams/).

## Reading this diagram

Edges between processes (`web`, `cli`) and data stores / external systems represent **process-level** TCP connectivity. They do **not** mean the process imports a foreign module's adapter. Module-level access is gated by [`../adr/0003-strict-module-api.md`](../adr/0003-strict-module-api.md): every cross-module read goes through the owner's Protocol. Edges to data stores carry a `via <module>/` label to make this distinction explicit.

For multi-consumer external clients (currently only Capital.com REST), the low-level HTTP client lives in `shared/clients/<name>/` and each consumer module publishes its own Protocol slice. See [`../adr/0019-shared-clients-for-multi-consumer-externals.md`](../adr/0019-shared-clients-for-multi-consumer-externals.md).

## Diagram

```mermaid
C4Container
    title Container View — Hedge1 Modular Monolith

    Person(trader, "Trader", "You")

    System_Boundary(hedge1, "Hedge1") {
        Container(web, "Web", "Python 3.12 / FastAPI / uvicorn", "Dashboard read API + UI + WebSocket listener (background task)")
        Container(cli, "CLI", "Python 3.12 / Typer", "hourly-chain, snapshot-collector — invoked by system cron")

        ContainerDb(pg, "PostgreSQL", "Postgres 16, public schema", "news, signals, trade_intents, trades, signal_outcomes, account_snapshots, ohlc_cache, llm_calls")
        ContainerDb(vec, "Qdrant", "Vector store, single collection", "news_embeddings — owned by news/")
    }

    System_Ext(news_apis, "News APIs", "GDELT / NewsAPI / Finnhub / EODHD")
    System_Ext(qwen, "Qwen (Ollama)", "Local LLM sidecar")
    System_Ext(strong_llm, "Strong LLM API", "GPT / Claude")
    System_Ext(capital_rest, "Capital.com REST", "OHLC + place orders + account state")
    System_Ext(capital_ws, "Capital.com WebSocket", "Price stream (confirmed) + position events (TBD)")
    System_Ext(telegram, "Telegram Bot API", "Push notifications")
    System_Ext(cron, "System cron", "Hourly + snapshot triggers")

    Rel(cron, cli, "Runs commands")
    Rel(trader, web, "HTTPS (browser)")
    Rel(trader, telegram, "Receives push")

    Rel(cli, pg, "R/W — via owning modules' services")
    Rel(cli, vec, "R/W — via news/ module")
    Rel(web, pg, "R — dashboard via owning modules; W — ws_listener via execution/")
    Rel(web, vec, "R — via news/ module (dashboard reads)")

    Rel(cli, news_apis, "Pulls news (via news/ adapters)")
    Rel(cli, qwen, "Scores relevance (via analysis/)")
    Rel(cli, strong_llm, "Generates signal (via analysis/)")
    Rel(cli, capital_rest, "via shared/clients/capital_com — used by portfolio/, market/, execution/")
    Rel(web, capital_ws, "Subscribe to price + (TBD) trade events — owned by web/ws_listener")
    Rel(cli, telegram, "Push on signal/trade events (via notifier/)")
    Rel(web, telegram, "Push on TradeClosed (from WS handler, via notifier/)")
```

## Containers

| Container | Tech | Responsibility |
|---|---|---|
| **Web** | FastAPI + uvicorn (single worker) | Serves the dashboard read API + UI; runs the WebSocket listener as a startup background task. |
| **CLI** | Typer | Cron-triggered jobs: `hourly-chain` (the news → signal → execute pipeline) and `snapshot-collector` (per-horizon price snapshots). One command per cron line. |
| **PostgreSQL** | Postgres 16, single DB, single `public` schema | Source of truth for everything except account state (which Capital.com owns). All modules write to public schema, ownership enforced by code review. See [`../adr/0007-single-postgres-public-schema.md`](../adr/0007-single-postgres-public-schema.md). |
| **Qdrant** | Single collection `news_embeddings` | Owned exclusively by `news/` for dedupe + retrieval of similar past news. See [`../adr/0008-news-owns-vector-store.md`](../adr/0008-news-owns-vector-store.md). |

Web and CLI ship as one container image with two entrypoints (different `CMD`). docker-compose runs them as separate services with the same image. See [`../adr/0010-two-entrypoints.md`](../adr/0010-two-entrypoints.md).

## Modules (in-process, single Python package)

10 modules + `shared/`, all under `src/`. Each module is self-contained, with the concerns `api`, `services`, `models`, `repo`, `adapters` (a module may use file or folder form per concern — see [`../adr/0002-module-first-folder-layout.md`](../adr/0002-module-first-folder-layout.md)). Cross-module access is **only through Protocol-based service interfaces** ([`../adr/0003-strict-module-api.md`](../adr/0003-strict-module-api.md)).

`Calls (modules)` lists Protocol-level dependencies on other modules. `Calls (external)` lists direct dependencies on external systems — either through a bundled adapter inside the module (single-consumer) or through `shared/clients/<name>/` (multi-consumer, per [`../adr/0019-shared-clients-for-multi-consumer-externals.md`](../adr/0019-shared-clients-for-multi-consumer-externals.md)).

| Module | Capability | Owns | Calls (modules) | Calls (external) | Called by (modules) |
|---|---|---|---|---|---|
| `news/` | Fetch from sources, full-text extract, dedupe (URL + semantic) | `news`, `source_watermarks`, `news_embeddings` | (none) | News APIs (GDELT/NewsAPI/Finnhub/EODHD — bundled), Qdrant (bundled) | `analysis`, `dashboard`, `orchestrator` |
| `analysis/` | Qwen filter → Strong LLM signal generation; LLM cost tracking | `signals`, `llm_calls` | `news`, `market` | Qwen (bundled), Strong LLM (bundled) | `dashboard`, `notifier`, `orchestrator`, `performance`, `risk` |
| `market/` | OHLC + current bar cache from Capital.com | `ohlc_cache` | (none) | Capital.com REST (via `shared/clients/capital_com`) | `analysis`, `performance` |
| `risk/` | Position sizing, SL/TP, position-conflict resolution → `TradeIntent` | `trade_intents` | `portfolio` (account state), `execution` (open trades), `analysis` (signals) | (none) | `dashboard`, `orchestrator` |
| `portfolio/` | Account snapshots cache for sizing (money/margin only) | `account_snapshots` | (none) | Capital.com REST (via `shared/clients/capital_com`) | `dashboard`, `risk` |
| `execution/` | Capital.com order placement, full trade lifecycle, open-positions read | `trades` | `notifier` (handle_close), `performance` (handle_close) | Capital.com REST (via `shared/clients/capital_com`) | `dashboard`, `notifier`, `orchestrator`, `performance`, `risk`, `web/ws_listener` |
| `performance/` | Forward price snapshots for all signals; trade outcome aggregation | `signal_outcomes` | `analysis` (signals), `execution` (trades), `market` (price) | (none) | `dashboard`, `execution.handle_close` |
| `notifier/` | Telegram push on signal/trade events + critical-error alerts | (none — stateless) | (none for sends; reads context lazily as needed) | Telegram Bot API (bundled) | all modules (via `alert`), `orchestrator`, `execution.handle_close` |
| `dashboard/` | Read API + UI for the trader | (none — read-only) | all other modules via service APIs | (HTTP from browser) | (HTTP from browser) |
| `orchestrator/` | Coordinates the hourly chain | (none) | `news`, `analysis`, `risk`, `execution`, `notifier`, `portfolio` | (none) | `cli` |
| `shared/` | DB base, logging, config, common types (`Asset`, `Direction`, `Horizon`), exceptions, `clients/capital_com/` (multi-consumer broker client) | (none — `clients/` is consumed by `execution/`, `portfolio/`, `market/` per ADR-0019) | (none) | (Capital.com REST is reached via `clients/capital_com/`; consumed by three business modules above) | all modules |

**Module dependency graph is acyclic.** Topological order (roots to leaves): `shared` → `{news, market, portfolio, analysis}` → `execution` → `notifier` → `performance` → `risk` → `{orchestrator, dashboard}`.

## Data stores

| Store | Tech | What it holds | Writers |
|---|---|---|---|
| PostgreSQL | Postgres 16 | All transactional state (see [`data-model.md`](data-model.md) for the full table list) | `news`, `analysis`, `market`, `risk`, `execution`, `portfolio`, `performance` |
| Qdrant | Qdrant | `news_embeddings` collection — dense vectors of news for semantic dedupe + similar-past retrieval | `news` only |

## Counts canonicalised

- **Bounded contexts**: 8 (news ingestion, news analysis, market data, risk, portfolio, execution, performance tracking, notification). These are the domains with their own model and language.
- **Modules**: 10. The 8 bounded contexts plus `dashboard/` (a read-only UI module, no bounded context of its own) and `orchestrator/` (coordination, not a domain). `shared/` is utility infrastructure and is not counted as a module.
- See [`glossary.md`](glossary.md) for the canonical definitions and [`../adr/0001-modular-monolith.md`](../adr/0001-modular-monolith.md) for the rationale.

## Frozen / planned

- **Frozen for v1**: live broker execution, multi-user, ML/statistical signal post-processing, historical-news backtest, reconciliation cron, metrics/traces, `errors` table. See [`../adr/0018-demo-only-execution.md`](../adr/0018-demo-only-execution.md), [`../adr/0009-no-reconciliation-cron.md`](../adr/0009-no-reconciliation-cron.md), [`../adr/0016-logs-only-observability.md`](../adr/0016-logs-only-observability.md).
- **Planned v2**: live trading via config switch; first microservice extraction = `analysis/` (LLM cost-heavy, stateless, easy to scale). See [`../adr/0001-modular-monolith.md`](../adr/0001-modular-monolith.md).
