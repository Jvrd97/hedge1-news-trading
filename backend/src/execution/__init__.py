"""execution module — places market orders on Capital.com and tracks their FSM.

Owns the `trade_intents` and `trades` tables. `risk/` persists a `TradeIntent`
via `execution.api.create_trade_intent`; the orchestrator then calls
`ExecutionService.execute(intent)` which drives the FSM
`PENDING -> SENT -> CONFIRMED|FAILED` (ADR-0011 per-step transactions,
ADR-0012 DB-only idempotency). Cross-module access is via `execution.api` only.
"""
