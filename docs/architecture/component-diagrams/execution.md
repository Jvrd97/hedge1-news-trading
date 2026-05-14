# Component: `execution/`

> C4 Level 3: internals of the order placement and trade lifecycle module.
> See [`../container-diagram.md`](../container-diagram.md) for the module roster.

## Responsibility

`execution/` is the only writer to the `trades` table. It accepts a `TradeIntent` from `risk/`, places the order on Capital.com (via `shared/clients/capital_com`), tracks the lifecycle, and applies updates from the WebSocket close events handled in the FastAPI process.

It enforces client-side idempotency ([`../../adr/0012-client-side-order-idempotency.md`](../../adr/0012-client-side-order-idempotency.md)) — the broker may or may not dedupe; we always do.

It also exposes the operational read of **open positions** (`list_open_trades()` — rows from `trades` with `status=FILLED AND closed_at IS NULL`) for `risk/`, `dashboard/`, and `performance/`. This responsibility moved to `execution/` per [`../../adr/0020-portfolio-money-only.md`](../../adr/0020-portfolio-money-only.md); `portfolio/` no longer exposes `list_open()`.

The Capital.com client itself lives in `shared/clients/capital_com/` and is shared with `portfolio/` and `market/` per [`../../adr/0019-shared-clients-for-multi-consumer-externals.md`](../../adr/0019-shared-clients-for-multi-consumer-externals.md). `execution/` does **not** own the client.

## Diagram

```mermaid
C4Component
    title execution/ — internal components

    Container_Boundary(execution, "execution/") {
        Component(svc, "ExecutionService", "Public Protocol API: execute, list_open_trades, list_closed_trades, handle_close_event")
        Component(idem, "IdempotencyGuard", "Checks trade_intent.status FSM before sending; advances to SENT after broker accept")
        Component(placer, "OrderPlacer", "Builds REST request, retries with exponential backoff, classifies broker rejection")
        Component(closer, "CloseHandler", "Invoked by WS handler in web/ — updates trade, fans out to notifier + performance")
        Component(repo, "TradesRepo", "asyncpg writes to trades")
    }

    Container_Boundary(shared_clients, "shared/clients/capital_com/") {
        Component(client, "CapitalComClient", "Auth-stateful HTTP client. Shared singleton — also used by portfolio/, market/. No business logic.")
    }

    Component_Ext(risk, "risk/", "execute, list_open_trades")
    Component_Ext(notifier, "notifier/")
    Component_Ext(performance, "performance/")
    Component_Ext(ws_listener, "web/ws_listener.py", "FastAPI startup task")
    System_Ext(capital_rest, "Capital.com REST")
    ContainerDb_Ext(pg, "PostgreSQL", "trades")

    Rel(risk, svc, "execute(trade_intent) -> Trade | FailureReason", "Protocol")
    Rel(risk, svc, "list_open_trades() -> list[Trade]", "Protocol")
    Rel(svc, idem, "guard(trade_intent.id, expected_status=PENDING)")
    Rel(idem, repo, "SELECT FOR UPDATE; reject if not PENDING")
    Rel(svc, placer, "place(trade_intent)")
    Rel(placer, client, "POST /positions with client_request_id = trade_intent.id")
    Rel(client, capital_rest, "HTTP")
    Rel(placer, repo, "UPDATE trade_intents.status = SENT then CONFIRMED")
    Rel(placer, repo, "INSERT trades row on confirmation")
    Rel(ws_listener, closer, "handle_close_event(broker_trade_id, exit_price, ...)")
    Rel(closer, repo, "UPDATE trades SET closed_at, exit_price, realized_pnl")
    Rel(closer, notifier, "notify(TradeClosed)")
    Rel(closer, performance, "record_trade_outcome(trade_id)")
```

## Key contract

```python
# src/execution/api.py
class ExecutionService(Protocol):
    async def execute(self, intent: TradeIntent) -> Trade | FailureReason:
        """Place an order on the broker, idempotently.

        Returns Trade on success. Returns FailureReason on REJECTED / FAILED.
        Never raises on broker-domain errors; only on programming errors.
        """

    async def list_open_trades(self) -> list[Trade]: ...
    async def list_closed_trades(self, since: datetime) -> list[Trade]: ...

    async def handle_close_event(self, event: BrokerCloseEvent) -> None:
        """Called by the WS listener in web/. Updates the matching trade,
        fans out TradeClosed to notifier + performance synchronously."""
```

## Idempotency state machine

Every `trade_intent` row has a `status` column with this transition table:

```
PENDING ──(IdempotencyGuard.acquire)──> SENT
SENT    ──(broker 2xx + parsed deal_id)──> CONFIRMED ──> Trade row created
SENT    ──(broker 4xx)──> REJECTED         (terminal)
SENT    ──(broker 5xx after 3 retries)──> FAILED  (terminal)
PENDING ──(MARKET_CLOSED rejection)──> retry next tick (status stays PENDING but with backoff_until field)
```

Re-entering `execute()` with an intent in a non-PENDING terminal state is a no-op that returns the existing `Trade` (or the `FailureReason`).

The intent's `id` (UUID) is also passed as `client_request_id` to the broker — defense-in-depth in case Capital.com does dedupe (see [`../../docs/architecture/risks.md`](../risks.md), RA-1).

## Retry classification

`OrderPlacer` classifies broker responses:

| Response | Class | Action |
|---|---|---|
| 2xx with deal ref | SUCCESS | advance to CONFIRMED, write `trades` row |
| 4xx `MARKET_CLOSED` | RETRY_NEXT_TICK | leave status `PENDING` with `backoff_until = next_market_open` |
| 4xx `INSUFFICIENT_MARGIN` / `INVALID_SIZE` | TERMINAL_REJECT | status `REJECTED`, alert (Risk module bug) |
| 4xx other | TERMINAL_REJECT | status `REJECTED`, alert |
| 5xx / network error | RETRY_IN_TICK | up to 3 attempts with exponential backoff (1s, 4s, 16s); on exhaustion → status `FAILED`, alert |

See [`../../adr/0012-client-side-order-idempotency.md`](../../adr/0012-client-side-order-idempotency.md) for the full policy.

## Close-event flow

The Capital.com WebSocket subscription lives in `src/web/ws_listener.py` (a FastAPI startup background task — see [`../../adr/0006-websocket-inside-fastapi.md`](../../adr/0006-websocket-inside-fastapi.md)). When a position-close event arrives (or, if RA-2 falsifies, when the periodic sync detects a gone position), the listener calls `execution.handle_close_event(...)`.

`CloseHandler` then:
1. Looks up the local `trades` row by `broker_deal_id`.
2. Updates `closed_at`, `exit_price`, `close_reason` (`SL_HIT` / `TP_HIT` / `MANUAL` / `OTHER`), computes `realized_pnl`.
3. Calls `notifier.notify(TradeClosed(...))`.
4. Calls `performance.record_trade_outcome(trade_id)` — synchronous, in-process.

This is direct fanout, not an event bus ([`../../adr/0004-direct-function-calls.md`](../../adr/0004-direct-function-calls.md)).

## What `execution/` does NOT do

- It does **not** decide whether to trade — Risk does.
- It does **not** size or set SL/TP — Risk does.
- It does **not** own the Capital.com HTTP client — `shared/clients/capital_com/` does ([`../../adr/0019-shared-clients-for-multi-consumer-externals.md`](../../adr/0019-shared-clients-for-multi-consumer-externals.md)). `portfolio/` and `market/` share the same client through composition.
- It does **not** call back into `portfolio/` after fills/closes. Account-state refresh is `portfolio/`'s own concern, refreshed by the orchestrator before risk evaluation ([`../../adr/0020-portfolio-money-only.md`](../../adr/0020-portfolio-money-only.md)).
- It does **not** compute aggregate P&L or summaries — `performance/` does, reading our `trades` table via `list_closed_trades()`.

## As built — slice 4c

The design above is the target shape. Slice 4c shipped a deliberately thinner
tracer; this section reconciles the diagram with the code.

**Module files**: `enums.py` (`AssetCode`, `TradeStatus`, `TradeEvent`,
`Direction`), `asset_mapping.py` (`AssetCode -> CapitalEpic`, `resolve_epic`,
`TRACER_ASSET`, `UnsupportedAssetError` — slice #1 maps only SPI→`US500`),
`models.py` (`TradeIntent`, `Trade` ORM), `repo.py`, `executor.py`
(`ExecutionServiceImpl` + the pure `fsm_next` transition table), `schemas.py`
(`TradeIntentDTO`, `TradeDTO`), `api.py` (Protocol + `create_trade_intent` +
`list_recent_trades`, re-exporting the asset-mapping surface for `risk/`).

**FSM**: `PENDING → SENT → CONFIRMED|FAILED`. There is no separate
`IdempotencyGuard` / `OrderPlacer` component — the FSM and idempotency live in
`executor.py`. Idempotency is purely structural: `trade_intents.signal_id`
UNIQUE, `trades.intent_id` UNIQUE, and the `trades_active_per_asset` partial
UNIQUE index. `execute()` resumes an existing trade by `intent_id` rather than
re-sending; a stuck `PENDING` found on re-entry is failed defensively.

**Order placement**: `POST /api/v1/positions` (market order, absolute
`stopLevel`/`limitLevel`) then `GET /api/v1/confirms/{ref}` polled 3× with a
200 ms backoff. There is **no** in-tick exponential-backoff retry — a transport
failure fails the trade defensively (`PENDING → FAILED`); a `SENT` trade whose
confirm never resolves is left for the slice #2 WS reconcile.

**Not yet built (post-tracer)**: `CloseHandler` / WS close-event flow,
`closed_at`/`closed_price` population, `notifier` fanout, `list_closed_trades`,
and the `performance/` integration. `closed_at`/`closed_price` columns exist on
`trades` but stay NULL in slice #1.

**Collaborators in 4c**: `risk/` builds the `TradeIntent` (via
`execution.api.create_trade_intent`) and `orchestrator/` calls
`ExecutionService.execute`. `portfolio/` is synced once per tick by the
orchestrator before risk evaluation. `dashboard/` reads `list_recent_trades`
for `GET /api/trades`.
