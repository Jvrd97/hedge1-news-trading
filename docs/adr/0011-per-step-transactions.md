# ADR-0011: Per-step transactions + idempotency via UNIQUE constraints; no chain-wide transaction

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

The hourly chain spans many external calls (news APIs, Qwen, Strong LLM, Capital.com) and produces many DB writes (`news`, `signals`, `llm_calls`, `trade_intents`, `trades`, `errors`). We have to choose how to wrap these in DB transactions, especially for retry / partial-failure scenarios.

A naive "one big transaction per chain run" is tempting for atomicity but disastrous in practice: it would hold a Postgres transaction open for tens of seconds across multiple LLM API calls, blocking other operations and risking lock pile-ups.

## Options considered

1. **Per-step transactions.** Each module's write happens in its own short transaction. Chain crashes in the middle leave a consistent partial state — some signals written, some not. Idempotency on writes via `UNIQUE` constraints handles re-runs.
2. **Per-news transactions.** One news item's full flow (analysis → risk → execution) wrapped in one TX. Atomic per news, but holds TX open across LLM and broker calls — still bad.
3. **No DB transactions at all.** Every INSERT autocommits. Idempotency entirely via `UNIQUE` constraints + UPSERT semantics. Maximum robustness, event-sourcing-like.

## Decision

**Option 1: per-step transactions, idempotency via `UNIQUE` constraints.**

- Each module's repo opens a short transaction for its own writes.
- Cross-module write coordination is impossible inside one TX (different repos, different sessions). We don't try.
- Re-running the chain on the same news set produces no duplicates because of:
  - `UNIQUE(content_hash)` on `news`.
  - `UNIQUE(news_id, asset)` on `signals`.
  - `UNIQUE(id)` on `trade_intents` (the UUID is generated inside Risk, never re-generated).
  - `UNIQUE(broker_deal_id)` on `trades`.
  - `UNIQUE(signal_id, horizon)` on `signal_outcomes`.
- A chain crash mid-flow leaves whatever was committed; the next run sees those rows and skips them.

We also use **Postgres advisory locks** to prevent overlapping chain runs:

```python
async with conn.transaction():
    acquired = await conn.fetchval("SELECT pg_try_advisory_lock($1)", HOURLY_CHAIN_KEY)
    if not acquired:
        return  # another run in flight
    try:
        await orchestrator.run_chain()
    finally:
        await conn.fetchval("SELECT pg_advisory_unlock($1)", HOURLY_CHAIN_KEY)
```

## Consequences

**Positive**:
- Chains can be retried freely. A timed-out hourly tick re-run on the next cron will pick up where it left off — already-written signals are skipped, missing ones are produced.
- DB transactions stay short (milliseconds), so DB contention is negligible.
- Failure semantics are local: a failure in the strong LLM call for news #2 does not roll back signals already produced for news #1.

**Negative**:
- No "all or nothing" guarantee across the chain. If the orchestrator crashes after writing a signal but before sending it through Risk → Execution, the signal exists without a trade. (Acceptable — every signal goes into the dataset regardless of execution.)
- Idempotency depends on getting `UNIQUE` constraints right for every write path. A missed `UNIQUE` is a duplicate-row hazard.

## Order-placement specific

Order placement to the broker is the only **external write** in the chain. Idempotency there is enforced by `trade_intents.status` FSM + `client_request_id`. See [`0012-client-side-order-idempotency.md`](0012-client-side-order-idempotency.md).

## Related

- [`0012-client-side-order-idempotency.md`](0012-client-side-order-idempotency.md)
- [`0014-async-stack.md`](0014-async-stack.md)
- [`../architecture/data-model.md`](../architecture/data-model.md)
- [`../architecture/data-flow/hourly-chain.md`](../architecture/data-flow/hourly-chain.md)
