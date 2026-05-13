# ADR-0015: Hard LLM cost cap with abort + alert

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

The strong LLM is the dominant variable cost of running Hedge1. Failure modes that could cause a runaway:
- A bug in the loop that re-issues the same call indefinitely.
- Falling into the cheap-remote fallback chain ([`0013-llm-filter-fallback-chain.md`](0013-llm-filter-fallback-chain.md)) silently — every news now incurs filter cost too.
- A burst of news (e.g. major market event with high source overlap before dedupe).

Provider-side billing alerts are reactive (you find out hours after the spend). We want the system to refuse to make calls before that happens.

## Decision

**Hard daily and monthly USD cap, enforced before every LLM call. Abort the tick on cap hit. Telegram alert.**

### Mechanism

1. Every LLM call (filter or signal) writes a row to `llm_calls` with `cost_usd` computed from `prompt_tokens × prompt_price + completion_tokens × completion_price` per the model's known pricing.
2. Before each new call, `analysis/CostTracker` runs:
   ```sql
   SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls
   WHERE created_at >= date_trunc('day', now() at time zone 'utc');
   ```
3. If the result is `>= LLM_DAILY_CAP_USD` (config), raise `LLMBudgetExceededError`. Same check for monthly.
4. The orchestrator catches `LLMBudgetExceededError` at the top of the chain, cancels remaining `asyncio` tasks for the tick, calls `notifier.alert("LLM cap reached: $X")`, and exits cleanly.
5. The next hourly cron will run the cap check again at the start. If still over (which it will be until the day rolls over), the chain skips the news fan-out entirely.

### Configuration

In `.env`:
```
LLM_DAILY_CAP_USD=5.00
LLM_MONTHLY_CAP_USD=80.00
```

These are conservative defaults appropriate for a single-user system at ~10 news/hour.

## Consequences

**Positive**:
- Bounded worst case. Even a runaway loop or a buggy fallback cannot spend more than `LLM_DAILY_CAP_USD` in a day.
- The trader sees in Telegram exactly when and why the system went silent.
- The dashboard shows actual spend daily / monthly (queries the same `llm_calls` table).

**Negative**:
- A high-news day can blow the cap before midnight UTC. The trader either raises the cap or accepts missing the rest of the day. Acceptable trade-off vs the alternative of unbounded spend.
- Slight overhead: one extra SQL query per LLM call. Negligible compared to LLM call latency.

## Cost-source extensibility

`llm_calls.cost_usd` is computed in code from a model-pricing table in `shared/pricing.py`. Adding a new model = updating the pricing table. Free models (Qwen) write `cost_usd = 0.0` so they are accounted but don't count toward the cap.

## What this rules out

- Soft warnings without a hard cap.
- Trusting provider-side billing alerts as the only safety net.
- Letting any module call an LLM directly. All LLM calls go through `analysis/`, where the tracker lives.

## Related

- [`0013-llm-filter-fallback-chain.md`](0013-llm-filter-fallback-chain.md)
- [`0016-logs-only-observability.md`](0016-logs-only-observability.md)
- [`../architecture/component-diagrams/analysis.md`](../architecture/component-diagrams/analysis.md)
