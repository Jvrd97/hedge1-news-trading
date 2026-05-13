# ADR-0020: `portfolio/` is account-state only; positions are read via `execution/`

- **Status**: Accepted
- **Date**: 2026-05-13
- **Supersedes**: none
- **Supersedes parts of**: [`0005-capital-com-as-sot.md`](0005-capital-com-as-sot.md) (amended in parallel — see "Related" below)

## Context

The architecture review surfaced a circular dependency between `portfolio/` and `execution/`:

- `portfolio.list_open()` called `execution.list_open_trades()` (forward arrow) to assemble its view of open positions.
- `execution.handle_fill` / `execution.handle_close` reached back into `portfolio/` (back arrow) to refresh cached account state.

Simultaneously `portfolio.list_open()` was specified to **reconcile** the local `trades` table with broker `GET /positions` — which contradicts [`0009-no-reconciliation-cron.md`](0009-no-reconciliation-cron.md) ("no reconciliation").

The root cause is that `portfolio/` was carrying **two distinct responsibilities**: (a) account state (balance, equity, available margin), and (b) the open-positions read API. These belong to different modules:

- **Account state** is the broker's authoritative answer to "how much money do I have, how much margin is in use". `portfolio/` is the right home.
- **Open positions** as we know them are rows in the `trades` table with `status=FILLED AND closed_at IS NULL`. `execution/` owns the `trades` table.

Splitting these responsibilities breaks the cycle and removes the implicit reconciliation contract.

## Options considered

1. **Keep `portfolio.list_open()` as hybrid aggregator** (status quo). Portfolio merges trades-table view with broker GET /positions on every call. — Rejected: cycle, reconciliation contradicts ADR-0009, two sources of truth for one read.
2. **`portfolio/` is account-state only; open positions live in `execution/`'s Protocol** (chosen). Two independent callers from `risk/`.
3. **New `positions/` module** owning a `positions` table. — Rejected: no `positions` table exists or is planned (ADR-0005 explicitly rules it out); adds a module with no own state.

## Decision

**Option 2.** `portfolio/` is sharply narrowed.

### `PortfolioService` Protocol (final shape)

```python
# src/portfolio/api.py
class PortfolioService(Protocol):
    async def snapshot_account(self) -> AccountSnapshot:
        """Latest cached account state: equity, balance, available_margin, used_margin.
        Read from account_snapshots; freshness is the caller's concern."""

    async def sync_from_broker(self) -> AccountSnapshot:
        """Force a fresh GET /accounts/preferences via shared/clients/capital_com,
        write a new account_snapshots row, return it."""
```

`portfolio.list_open()` is **removed**. `portfolio/` owns `account_snapshots` and nothing else.

### Open-positions read path

- `risk/` (and any other consumer needing open positions) calls `execution.list_open_trades()`.
- `execution.list_open_trades()` returns rows from the `trades` table where `status=FILLED AND closed_at IS NULL`.
- For canonical broker truth, the orchestrator forces `portfolio.sync_from_broker()` before risk evaluation — that refreshes account state, which is the path where broker truth matters most (sizing decisions).
- Standalone "is broker view drifted from local view?" check is **not** automated. ADR-0009 forbids the reconciliation cron; the trader notices via dashboard or Telegram alerts on broker rejections.

### `risk/` dependencies

`risk/` now has **two** module dependencies for trade evaluation:

| Need | Call | Reason |
|---|---|---|
| How much margin can I commit? | `portfolio.snapshot_account()` | Sizing input |
| Do I already have an open position on this asset? | `execution.list_open_trades()` | Position-conflict resolution |

These are two independent arrows. There is **no module path** from `portfolio/` to `execution/` (or back).

### `execution/` post-fill behaviour

- `execution.handle_fill` writes to `trades` and returns. No call into `portfolio/`.
- `execution.handle_close` writes to `trades`, calls `notifier.notify(TradeClosed)` and `performance.record_trade_outcome(...)`. **No call into `portfolio/`**.
- Account-state freshness post-fill is `portfolio/`'s own concern, refreshed by the orchestrator (or by the next snapshot-collector tick) — not pushed by `execution/`.

## Consequences

**Positive**:
- The `execution ↔ portfolio` cycle is broken.
- `portfolio/` has a single, clean responsibility (money/margin proxy).
- Reconciliation contradiction with ADR-0009 is resolved — no module attempts to merge local and broker views.
- The Protocol seam stays narrow for both modules.

**Negative**:
- Callers that previously got "money + positions" from one call now make two. Concretely: `dashboard/` and `risk/`. Acceptable — neither is a hot loop.
- Possible short-term drift: the local `trades` table can disagree with broker `GET /positions` if a broker-side cancellation or out-of-band action occurred between syncs. We accept this because:
  - ADR-0012 (client-side idempotency) and ADR-0011 (per-step TX) minimise the conditions that produce drift.
  - Pre-risk forced sync (`portfolio.sync_from_broker()`) catches account-level discrepancies in the path where money decisions are made.
  - The trader is paged via Telegram on every broker rejection / failure, so silent drift surfaces fast.

## What this rules out

- `portfolio.list_open()` as a callable in any code, doc, diagram, or future PR.
- A module arrow from `portfolio/` to `execution/` (or back).
- `execution/` reaching into `portfolio/` after fills/closes for cache invalidation.
- Reconciliation logic that compares local trades to broker positions inside any module.

## Implementation notes for future code

- `src/composition.py` no longer wires `ExecutionService` as a dependency of `PortfolioService`.
- `risk/` accepts both `PortfolioService` and `ExecutionService` via constructor injection.
- The hourly chain in `orchestrator/` calls `portfolio.sync_from_broker()` before `risk.evaluate(signal)`. See [`../architecture/data-flow/hourly-chain.md`](../architecture/data-flow/hourly-chain.md).

## Related

- [`0003-strict-module-api.md`](0003-strict-module-api.md) — Protocol-based access enforcement
- [`0005-capital-com-as-sot.md`](0005-capital-com-as-sot.md) — amended in parallel: positions SoT softened to "operational read from trades table; account state stays broker SoT"
- [`0009-no-reconciliation-cron.md`](0009-no-reconciliation-cron.md) — reinforced by this decision
- [`0011-per-step-transactions.md`](0011-per-step-transactions.md), [`0012-client-side-order-idempotency.md`](0012-client-side-order-idempotency.md) — drift defences
- [`0019-shared-clients-for-multi-consumer-externals.md`](0019-shared-clients-for-multi-consumer-externals.md) — the adapter-side change that makes this ADR's split clean (portfolio no longer depends on execution for broker IO)
- [`../architecture/container-diagram.md`](../architecture/container-diagram.md) — module table updated
- [`../architecture/data-flow/hourly-chain.md`](../architecture/data-flow/hourly-chain.md) — sequence updated
- [`../architecture/glossary.md`](../architecture/glossary.md) — `Position` definition rewritten
