# Flow: Trade Close Event

> Triggered by Capital.com when an open position closes (SL hit, TP hit, manual, or other).
> Modules involved: `web/ws_listener.py`, `execution/`, `notifier/`, `performance/`.

> **STATUS NOTE.** This flow assumes Capital.com WebSocket emits position-close events. That is **RA-2** in [`../risks.md`](../risks.md) and is **not yet validated**. If the spike falsifies it, this flow is replaced by [trade-close-via-polling.md](#fallback-flow-if-ws-does-not-carry-trade-events) below.

## Pre-conditions (assumed-WS path)

- `hedge1-web` container is up; FastAPI startup task `ws_listener` has connected to Capital.com WS.
- Subscription includes account/position events (or whatever Capital.com calls them).
- A `trades` row with `status = CONFIRMED` and matching `broker_deal_id` exists.

## Happy path (WS carries trade events)

```mermaid
sequenceDiagram
    autonumber
    participant Cap as Capital.com WS
    participant Listener as web/ws_listener.py
    participant Exec as execution
    participant PG as PostgreSQL
    participant Notif as notifier
    participant Perf as performance
    participant Mkt as market
    participant TG as Telegram

    Note over Cap: SL/TP hit OR position closed by broker
    Cap-->>Listener: position_closed event {deal_id, exit_price, close_reason, ts}

    Listener->>Exec: handle_close_event(event)
    Exec->>PG: SELECT FOR UPDATE trades WHERE broker_deal_id = ?
    Note over Exec: If already closed in DB (idempotency): no-op, return.
    Exec->>Exec: compute realized_pnl = (exit - entry) * size * direction_sign
    Exec->>PG: UPDATE trades SET closed_at, exit_price, realized_pnl, close_reason

    par fanout (synchronous, direct calls)
        Exec->>Notif: notify(TradeClosed)
        Notif->>TG: push "BRENT closed +1.4% via TP_HIT"
    and
        Exec->>Perf: record_trade_outcome(trade_id)
        Perf->>Mkt: get_price_at(asset, closed_at)
        Mkt-->>Perf: reference price
        Perf->>PG: ensure outcome aggregate row exists/updated
    end

    Exec-->>Listener: ack
```

## Fallback flow (if WS does NOT carry trade events)

In this case, `web/ws_listener.py` only handles price stream (current-bar updates for `market/`). A new `position-sync` cron command runs every 5–10 minutes:

```mermaid
sequenceDiagram
    autonumber
    participant Cron as System cron (5-10 min)
    participant CLI as Typer CLI
    participant Port as portfolio
    participant Cap as Capital.com REST
    participant Exec as execution
    participant PG as PostgreSQL
    participant Notif as notifier
    participant Perf as performance
    participant TG as Telegram

    Cron->>CLI: position-sync
    CLI->>Port: sync_from_broker()
    Port->>Cap: GET /positions
    Cap-->>Port: current open list
    Port->>Exec: list_open_trades()
    Exec->>PG: SELECT * FROM trades WHERE closed_at IS NULL
    Exec-->>Port: local open list

    Port->>Port: diff = local_open \ broker_open  (closed since last sync)

    loop for each disappeared trade
        Port->>Cap: GET /positions/{deal_id}/history (or equivalent)
        Cap-->>Port: close details (exit_price, ts, reason)
        Port->>Exec: handle_close_event(synthetic_event)
        Note over Exec: same handler as the WS path — idempotent
    end
```

This requires a new ADR (would be **ADR-019: Position-sync fast cron as RA-2 fallback**) to be added if/when the spike confirms WS does not carry these events.

## Failure modes

### Listener disconnected at the moment the event fires

- Listener missed the event.
- On reconnect (auto-reconnect with backoff), listener calls `portfolio.sync_from_broker()` to recover any closes that happened during the gap.
- This is the same flow as the polling fallback, so the fallback code is useful insurance even if WS does carry events.
- See [`../../adr/0006-websocket-inside-fastapi.md`](../../adr/0006-websocket-inside-fastapi.md).

### Duplicate close event (e.g. WS replay + polling sync both fire)

- `execution.handle_close_event` does `SELECT FOR UPDATE`; if `closed_at IS NOT NULL`, it returns no-op without re-firing notifier or performance.
- Telegram does not get a duplicate.

### `notifier` raises (Telegram outage)

- Wrapped in try/except inside `execution.handle_close_event`. Trade is already updated in DB. Failure goes to `errors` table; the trader will see the missed notification on the dashboard.
- We do not retry Telegram in v1 — the dashboard is the durable channel.

### `performance.record_trade_outcome` raises

- Same handling: try/except, log to `errors`, dashboard reads from `trades` directly so the close is visible regardless.
- Outcome computation can be re-run later via a CLI repair command.

## Latency budget

| Step | Budget |
|---|---|
| WS event → handler | < 100 ms (in-process) |
| DB update | < 50 ms |
| Telegram push | < 500 ms |
| Performance write | < 100 ms |
| **Total close-to-notification** | < 1 s in WS path; up to 10 min in polling fallback |
