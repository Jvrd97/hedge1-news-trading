# ADR-0006: WebSocket listener inside FastAPI startup background task

- **Status**: Accepted (with caveat — depends on Capital.com spike, see [Risk note](#risk-note) below)
- **Date**: 2026-05-13

## Context

We need a long-running connection to Capital.com WebSocket for two purposes:

- **6a — Price stream**. Get current-bar updates for the 6 instruments in our universe, populate `ohlc_cache` between full refreshes. Capital.com WS for prices is **confirmed** (40-instrument cap, sufficient).
- **6b — Trade events**. Detect position closes (SL hit, TP hit) in near-real-time so the trader gets a Telegram notification within seconds. Capital.com WS for trade events is **NOT confirmed** in public docs ([`../architecture/risks.md`](../architecture/risks.md), RA-2).

A long-running connection means the monolith needs an always-on process. The grilling produced three options:

1. **Separate worker process.** Three entrypoints total: web, cli, worker. Worker holds the WS connection. Cleanest separation but more containers and one more thing to operate.
2. **WS inside FastAPI startup task.** `web` process runs both the dashboard HTTP server and a background asyncio task that owns the WS connection. Two entrypoints total.
3. **CLI-driven `listen-broker` command.** One CLI entrypoint type, run as a long-lived systemd service. Same model as the cron CLIs but never exiting.

## Decision

**Option 2: WebSocket listener inside FastAPI as a startup background task.**

- `src/web/main.py` defines a FastAPI app. On `@app.on_event("startup")` (or equivalent lifespan handler) it `asyncio.create_task(ws_listener.run())`.
- `src/web/ws_listener.py` owns: connection, subscription, reconnect-with-backoff, dispatch of price events to `market/` and trade events to `execution.handle_close_event`.
- We get two entrypoints total: `hedge1-web` and `hedge1-cli`. See [`0010-two-entrypoints.md`](0010-two-entrypoints.md).

## Consequences

**Positive**:
- One fewer container in `docker-compose.yml`.
- The same process that serves the dashboard owns the live state — no IPC between the listener and dashboard reads.
- The WS handler can call `execution.handle_close_event` directly (in-process), preserving [`0004-direct-function-calls.md`](0004-direct-function-calls.md).

**Negative**:
- Restarting the web process drops the WS connection; an event arriving during the restart window is lost.
- Running long-lived async tasks inside FastAPI requires careful lifespan management (cancellation on shutdown, exception logging, automatic restart of the task on inner exception).
- A bug in the WS handler can take down the dashboard (same process). Mitigated by wrapping the entire `ws_listener.run()` in a top-level supervisor that catches and logs all exceptions, then restarts after backoff.

**Mitigation for restart gap**:
- On WS reconnect (whether after a network blip or a process restart), `ws_listener` calls `portfolio.sync_from_broker()` to detect any closes that happened during the gap. This is the same fallback used in [`../architecture/data-flow/trade-close-event.md`](../architecture/data-flow/trade-close-event.md).

## Risk note

This ADR splits into 6a/6b/6c based on Capital.com spike outcomes (see [`../architecture/risks.md`](../architecture/risks.md), RA-2 and RA-2b):

- **6a (price stream)** stands regardless. WS is confirmed for prices. Drives current-bar updates in `market/`.

- **6b (trade close detection — existence of events)** depends on RA-2 (do trade/position events exist on the WS at all?).
  - If **YES** → keep this ADR as-is for the close fanout (`web/ws_listener` → `execution.handle_close_event`).
  - If **NO** → introduce a future ADR for a `position-sync` fast cron (5–10 min interval) running `portfolio.sync_from_broker()` plus a one-off `execution/`-internal sync that updates `trades.closed_at`. Remove WS-based close fanout. The data-flow [`../architecture/data-flow/trade-close-event.md`](../architecture/data-flow/trade-close-event.md) already documents this fallback.

- **6c (delivery semantics, RA-2b)** addresses what happens **if** WS trade events exist but ship at-most-once and without a replay buffer.
  - **Dedupe-on-receive is the standing policy.** The WS handler in `web/ws_listener.py` is responsible for de-duplication regardless of broker-side guarantees:
    - Each incoming close event is matched to the local `trades` row by `broker_deal_id`.
    - If the row is already in a terminal closed state (`closed_at IS NOT NULL`), the event is logged at `INFO` and dropped silently.
    - If the row is open, the close is applied transactionally (per [`0011-per-step-transactions.md`](0011-per-step-transactions.md)) and fanout proceeds.
  - **Reconnect gap recovery is the standing policy.** On every WS reconnect, the listener calls `portfolio.sync_from_broker()` (this ADR's existing mitigation) AND triggers an `execution/`-internal pass that closes any local `trades` rows whose broker counterpart no longer appears in `GET /positions`. This is a one-off "did we miss anything?" sweep — not a continuous reconciliation (ADR-0009 still stands).
  - These two together (dedupe + reconnect sweep) make the system RA-2b-safe under any of: at-least-once / at-most-once / out-of-order delivery. The data-flow [`../architecture/data-flow/trade-close-event.md`](../architecture/data-flow/trade-close-event.md) describes the dedupe-on-receive failure section.

Implementation order: **do the spike first**. The price-stream listener can ship regardless; the close-detection branch (6b/6c) waits.

## Related

- [`0005-capital-com-as-sot.md`](0005-capital-com-as-sot.md)
- [`0010-two-entrypoints.md`](0010-two-entrypoints.md)
- [`0014-async-stack.md`](0014-async-stack.md)
- [`../architecture/risks.md`](../architecture/risks.md)
