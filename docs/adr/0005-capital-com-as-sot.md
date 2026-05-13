# ADR-0005: Capital.com as source of truth for account state; trades table as operational read for positions

- **Status**: Accepted
- **Date**: 2026-05-13
- **Amended**: 2026-05-13 (positions read path narrowed; see [`0020-portfolio-money-only.md`](0020-portfolio-money-only.md))

## Context

A trading system has two candidates for the source of truth on open positions and account balance: the broker, or our own database. Picking the broker means lower drift risk; picking our own DB means lower latency reads but a constant reconciliation problem.

Hedge1 is single-user, fully automated, demo account. No human is going to manually click "close" in the broker UI ([`0009-no-reconciliation-cron.md`](0009-no-reconciliation-cron.md)). But Capital.com is the entity that actually executes SL/TP and computes margin / equity.

The original (pre-amendment) decision treated **positions** and **account state** as one bundle, both broker-SoT, both proxied through `portfolio.list_open()`. The architecture review surfaced two problems with that:

1. `portfolio.list_open()` required reconciliation between the local `trades` table and broker `GET /positions` — which directly contradicts ADR-0009 ("no reconciliation").
2. The reconciliation contract entrenched a `portfolio ↔ execution` cycle, since `portfolio.list_open()` needed `execution.list_open_trades()` as one of its two inputs.

[ADR-0020](0020-portfolio-money-only.md) resolves both by splitting `portfolio/` (account state only) from `execution/` (owns `trades`, owns the open-positions read). This ADR is amended in parallel to narrow what "SoT" claims.

## Options considered

1. **Capital.com is SoT for everything (positions + account state).** Our DB only caches account snapshots and trade history. Every Risk decision reconciles. — Rejected after review: forces the reconciliation contract.
2. **Our DB is SoT.** Write our state on placement and close events; reconcile periodically. — Rejected upfront: WS event semantics not confirmed, and a bug in our state can cause phantom positions.
3. **Split SoT** (chosen). Account state stays broker-SoT (refreshed before risk decisions). Open positions are read from the local `trades` table (`status=FILLED AND closed_at IS NULL`); broker `GET /positions` is consulted only when sizing forces a fresh sync, and there is no automated cross-check.

## Decision

**Option 3 — split SoT.**

### Account state — broker SoT

- The broker is authoritative for `equity`, `balance`, `available_margin`, `used_margin`.
- `account_snapshots` table is a periodic / on-demand cache, owned by `portfolio/`.
- Before any Risk decision, the orchestrator calls `portfolio.sync_from_broker()` → fresh GET via `shared/clients/capital_com` → new `account_snapshots` row.

### Open positions — local `trades` table as operational read

- `execution.list_open_trades()` returns rows from the local `trades` table where `status=FILLED AND closed_at IS NULL`. This is the canonical operational answer to "what positions are open right now" for `risk/`, `dashboard/`, and `performance/`.
- The broker is the *ultimate* authority — if a broker-side event (margin call, manual intervention) closes a position out-of-band, our `trades` table is stale until the next close-event arrives (via WS in [`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)) or until a deliberate sync.
- We accept short-term drift between local `trades` and broker `GET /positions`. Defences: client-side order idempotency ([`0012-client-side-order-idempotency.md`](0012-client-side-order-idempotency.md)), per-step transactions ([`0011-per-step-transactions.md`](0011-per-step-transactions.md)), close-event fanout from the WS handler.
- We never have a `positions` table. There is no logical separation between "Trade with `closed_at IS NULL`" and "Position".

### Closed trades

- Closed trades stay in our DB as the SoT for **history** (`trades` table — owned by `execution/`). The broker provides closing prices via WS events; we record them and never re-read history from the broker.

## Consequences

**Positive**:
- No reconciliation logic. ADR-0009 stands.
- The module graph is acyclic: `portfolio/` no longer depends on `execution/`, and vice versa.
- SL/TP closes are observed at the broker's rate of truth via WS — same as before.
- Sizing decisions (the path where money matters) always see a fresh account snapshot.

**Negative**:
- Possible drift between local `trades.status=FILLED AND closed_at IS NULL` and the broker's actual position set. Mitigations listed above; the trader is paged on broker rejections so silent divergence surfaces fast.
- We are coupled to broker semantics: their notion of "deal reference", "fill state", "close reason". A future broker swap requires `portfolio/`, `execution/`, `market/` and `shared/clients/capital_com/` rewrites ([`0018-demo-only-execution.md`](0018-demo-only-execution.md) and the v2 live-trading flag mitigate but do not eliminate this).

## What this rules out

- A `positions` table.
- Risk evaluating from cached account snapshots without a fresh sync (`portfolio.sync_from_broker()` before each tick).
- A `portfolio.list_open()` method ([`0020-portfolio-money-only.md`](0020-portfolio-money-only.md) made the removal explicit).
- A reconciliation cron between `trades` and broker `GET /positions` ([`0009-no-reconciliation-cron.md`](0009-no-reconciliation-cron.md)).
- Treating `trades.closed_at` as authoritative without WS / polling confirmation from the broker.

## Related

- [`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md) — WS-based close detection (the second mechanism keeping local `trades` close to broker truth)
- [`0009-no-reconciliation-cron.md`](0009-no-reconciliation-cron.md) — reinforced by this amendment
- [`0012-client-side-order-idempotency.md`](0012-client-side-order-idempotency.md), [`0011-per-step-transactions.md`](0011-per-step-transactions.md) — drift defences
- [`0019-shared-clients-for-multi-consumer-externals.md`](0019-shared-clients-for-multi-consumer-externals.md) — the adapter split that makes `portfolio/` independent of `execution/`
- [`0020-portfolio-money-only.md`](0020-portfolio-money-only.md) — the module split this amendment justifies
- [`../architecture/risks.md`](../architecture/risks.md) — RA-1, RA-2, RA-2b affect the validity of WS-based close detection
