# ADR-0009: No reconciliation cron — hourly sync is enough

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

In a system where the broker is the source of truth ([`0005-capital-com-as-sot.md`](0005-capital-com-as-sot.md)) and our DB is a cache, the standard pattern is to run a periodic reconciliation job: compare our cached state to the broker's authoritative state, alert on drift, optionally auto-correct.

Hedge1 is single-user. The system owns the trading account. We do not click around in the Capital.com web UI manually. The only ways for state to drift are:
- A bug in our code.
- A broker-side action we missed (SL/TP hit during a brief outage).

The hourly chain already begins with `portfolio.sync_from_broker()` (because Risk needs fresh state). The WebSocket close listener ([`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)) catches close events live (or, in the polling fallback, every 5–10 minutes).

## Options considered

1. **No reconciliation cron.** Trust the hourly sync + WS / polling. If drift happens, we'll see it in the next hour's chain or via dashboard inspection.
2. **Daily reconciliation.** Once a day, full diff between our `trades` history and broker's `GET /history`. Alert on mismatch. No auto-fix.
3. **Daily reconciliation + auto-sync.** Same as above, but on mismatch we update our DB to match the broker's view.

## Decision

**Option 1: no reconciliation cron.**

The implicit contract is: **the trader does not perform manual broker actions**. If they do, behaviour is undefined.

If the spike outcome ([`../architecture/risks.md`](../architecture/risks.md), RA-2) forces us into the polling fallback for close detection, that polling **is** effectively the reconciliation job — running every 5–10 minutes and detecting any closed-position discrepancy.

## Consequences

**Positive**:
- One fewer cron, one fewer code path.
- No alert fatigue from spurious drift alarms.

**Negative**:
- A silent bug that causes our cached state to lag could go unnoticed for up to an hour (or up to 5–10 minutes in the polling fallback).
- If the trader manually closes a position in the Capital.com UI, our `trades` row stays open until the next sync — and the SL/TP we have locally is irrelevant.

**Mitigation**:
- The dashboard's open-positions view always proxies to a live `portfolio.list_open()` call (which syncs from broker), so what the trader sees is always fresh.
- We document the "no manual broker actions" contract in `README.md`.

## When this might flip

- If we ever go live ([`0018-demo-only-execution.md`](0018-demo-only-execution.md)) with real money. At that point a daily reconciliation with on-call alerting is cheap insurance.
- If the trader genuinely needs to manually intervene (e.g. emergency close all positions), we add a CLI command + reconciliation behaviour to handle the aftermath.

## Related

- [`0005-capital-com-as-sot.md`](0005-capital-com-as-sot.md)
- [`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)
- [`0018-demo-only-execution.md`](0018-demo-only-execution.md)
