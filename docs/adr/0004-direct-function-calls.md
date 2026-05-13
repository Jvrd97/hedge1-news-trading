# ADR-0004: Direct function calls instead of in-process event bus

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

In a modular monolith ([`0001-modular-monolith.md`](0001-modular-monolith.md)), the orchestrator needs to coordinate `news` → `analysis` → `risk` → `execution` → `notifier`. Two common patterns:

- **Direct calls** — orchestrator imports each Protocol and `await`s in sequence.
- **In-process event bus** — modules publish events (`SignalGenerated`, `TradeOpened`, `TradeClosed`); handlers subscribe.

The bus pattern is appealing for the cross-cutting reactions (notifier, performance tracker, dashboard cache invalidation), where multiple modules want to react to the same event without the producer knowing.

## Options considered

1. **All direct calls** — orchestrator owns the sequence; cross-cutting reactions are explicit calls inside the producer.
2. **Full event bus** — every cross-module interaction is a published event with subscribers.
3. **Hybrid** — main pipeline is direct calls; cross-cutting reactions (notify, dashboard, performance) listen on an in-process event bus.

## Decision

**Option 1: all direct calls** through Protocol-based service interfaces.

- The orchestrator explicitly calls `news`, then `analysis`, then `risk`, then `execution`, then `notifier`.
- The WebSocket close handler in `web/ws_listener.py` explicitly calls `execution.handle_close_event`, which then explicitly calls `notifier.notify` and `performance.record_trade_outcome`.
- No event bus library, no `pub/sub` infrastructure.

## Consequences

**Positive**:
- Tracing the flow of an action requires reading one file (the orchestrator or the WS handler), not chasing handlers across the codebase.
- Failures are local — when `notifier` raises, `execution` sees it and decides what to do (log to `errors`, continue) rather than the bus silently swallowing it.
- Type-checked end-to-end. mypy verifies that the producer's call signature matches the consumer's Protocol.
- No new infrastructure to learn or operate.

**Negative**:
- Adding a new reactor to an event (e.g. "also write to a metrics sink when a trade closes") means editing the producer. We accept this — there are very few such reactors in this system.
- Higher coupling: `execution` knows it must call `notifier` and `performance` on close. If we ever want to add a fifth reactor it's another producer edit.

## When this might flip

If we hit a case where 4+ modules need to react to the same event AND the producer should not know about them (e.g. plugin system for the trader to add custom reactions), an event bus becomes attractive. Until then it would be infrastructure with no return.

## Related

- [`0001-modular-monolith.md`](0001-modular-monolith.md)
- [`0003-strict-module-api.md`](0003-strict-module-api.md)
- [`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)
