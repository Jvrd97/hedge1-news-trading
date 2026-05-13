# ADR-0019: Multi-consumer external clients live in `shared/clients/`

- **Status**: Accepted
- **Date**: 2026-05-13
- **Supersedes**: none
- **Superseded by**: none

## Context

ADR-0003 forbids cross-module SQL and any direct access to another module's adapter. The implicit corollary, until now, was that **one external system maps to one module that bundles** (the SDK + the data + the Protocol). This worked cleanly for single-consumer externals (Qdrant in `news/`, Qwen in `analysis/`, Telegram in `notifier/`), but broke down for **Capital.com REST**, which has three legitimate consumers:

- `execution/` — places, modifies, closes orders.
- `portfolio/` — reads account state for sizing (equity, margin).
- `market/` — pulls OHLC and current-bar price data.

The pre-ADR-0019 model named `execution/` as the implicit adapter owner. That forced `portfolio.sync_from_broker()` and `market.get_ohlc()` to call into `execution/` for raw HTTP — which (a) created a fat `ExecutionService` Protocol mixing business operations with infrastructure proxies, and (b) entrenched the `execution ↔ portfolio` cycle the architecture review flagged.

We need an explicit policy for "what happens when 2+ modules legitimately need to talk to the same external system".

## Options considered

1. **Single-owner bundle (status quo, "Option 1 fused")**. Pick one business module per external. Others go through it. — Rejected: produces fat Protocols, hides cycles, conflates infrastructure with business.

2. **Low-level client in `shared/clients/`, per-module Protocol slices**. The auth/HTTP/retry layer lives in `shared/clients/<name>/`. Each business module imports it and publishes its own Protocol for its slice of operations. — Chosen.

3. **Dedicated top-level `broker_adapter/` module**. A new business-level module hosts the client. — Rejected: this module would have no tables, no Protocol API in the ADR-0003 sense (its classes are imported, not injected behind a Protocol), and concept-wise it is infrastructure, not business.

## Decision

**Option 2.**

- A multi-consumer external client lives in `src/shared/clients/<name>/`. Structure:
  ```
  src/shared/clients/capital_com/
      __init__.py
      client.py        # auth-stateful HTTP client (httpx.AsyncClient + session token + rate-limit)
      dtos.py          # Pydantic DTOs for request/response
      exceptions.py    # typed exceptions: BrokerAuthError, BrokerRateLimit, BrokerRejected, BrokerUnavailable
  ```
- The client contains **no business logic**: no SL/TP semantics, no position-conflict resolution, no caching policy decisions. Just auth, retries, rate-limit, raw HTTP, typed errors.
- Each business module that needs the external imports the client AND publishes its **own** Protocol in `src/<module>/api.py` for its slice of operations:
  - `execution.api.ExecutionService` — `place_order`, `modify_sl_tp`, `close_position`.
  - `portfolio.api.PortfolioService` — `snapshot_account`, `sync_from_broker`.
  - `market.api.MarketDataService` — `get_ohlc`, `current_bar`.
- `src/composition.py` builds **one** `CapitalComClient` instance at startup (auth-stateful — one session token) and injects it into all three services.

### Single-consumer externals are unchanged

The bundle model still applies when there is exactly one consumer. Current single-consumer externals:

| External | Owner module | Why bundle is fine |
|---|---|---|
| Qdrant | `news/` | Only `news/` reads/writes embeddings ([`0008-news-owns-vector-store.md`](0008-news-owns-vector-store.md)) |
| Qwen (Ollama) | `analysis/` | Only `analysis/` runs the relevance filter |
| Strong LLM (OpenAI/Anthropic) | `analysis/` | Only `analysis/` generates signals; cost cap ([`0015-llm-cost-cap.md`](0015-llm-cost-cap.md)) |
| News source APIs (GDELT/NewsAPI/Finnhub/EODHD) | `news/` | Only `news/` ingests |
| Telegram Bot API | `notifier/` | Only `notifier/` pushes; alert path is in-process call |
| Capital.com WebSocket | `web/` (FastAPI startup task, [`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)) | The WS handler dispatches to `market/` (price events) and `execution/` (close events) via in-process function calls |

If any of these picks up a second legitimate consumer later, it migrates to `shared/clients/<name>/` per this ADR — the migration is small (move client code, publish per-module Protocols, update composition).

## Consequences

**Positive**:
- Module Protocols stay narrowly bounded by domain — `ExecutionService` is about orders, `PortfolioService` is about account state, `MarketDataService` is about prices. No infrastructure prose leaks into the Protocol seam.
- The `execution ↔ portfolio` cycle disappears at the source ([`0020-portfolio-money-only.md`](0020-portfolio-money-only.md) reinforces this).
- Tests per module mock only the slice they use (e.g. `portfolio/` tests stub `CapitalComClient.get_positions`, not a fat `ExecutionService`).
- Future externals scale linearly: one new client folder under `shared/clients/`, plus a Protocol slice per consumer module.

**Negative**:
- `shared/` is no longer purely utilitarian. It now hosts stateful HTTP clients alongside `shared/db`, `shared/logging`, `shared/config`. Glossary must explicitly carve out `shared/clients/`.
- All three consumer modules import the same client class — a refactor of the client signature touches three callers in the same commit. Acceptable in one repo.

**Mitigation for `shared/` drift**:
- Code review rule: `shared/clients/<name>/` contains **no business logic, no DB I/O, no policy decisions**. It is the HTTP boundary and nothing else. Business rules (idempotency state machine, cost cap, sizing) live in the consumer modules where they belong.

## What this rules out

- A `broker_adapter/` top-level module (rejected option 3).
- Any business module importing another business module's adapter (already forbidden by ADR-0003).
- Putting a Protocol in `shared/clients/` — the Protocols live in the consumer modules' `api.py`. The client itself is a class, not a Protocol.
- A Protocol that proxies broker-IO from one business module to another (e.g. `ExecutionService.fetch_open_positions_from_broker` for `portfolio/`'s benefit).

## Related

- [`0003-strict-module-api.md`](0003-strict-module-api.md) — the Protocol-based access rule that this ADR builds on
- [`0005-capital-com-as-sot.md`](0005-capital-com-as-sot.md) — amended in parallel: positions SoT softened
- [`0007-single-postgres-public-schema.md`](0007-single-postgres-public-schema.md) — the analogous decision on the DB side: shared infrastructure, module-scoped ownership of tables
- [`0008-news-owns-vector-store.md`](0008-news-owns-vector-store.md) — single-consumer external; bundle stays
- [`0020-portfolio-money-only.md`](0020-portfolio-money-only.md) — the cycle break this ADR enables
- [`../architecture/container-diagram.md`](../architecture/container-diagram.md) — module call table updated for "Calls (external)" column
- [`../architecture/glossary.md`](../architecture/glossary.md) — `Adapter` and `Adapter owner` redefined
