# ADR-0013: LLM filter fallback chain — Qwen → cheap remote LLM → abort

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

Every news item gets a relevance score per asset before being considered for the strong LLM signal call. The default scorer is **Qwen** (local LLM via Ollama / vLLM). If Qwen is down, three options:

1. Skip filtering — every news goes to the strong LLM. Cost ↑ by N×.
2. Use a heuristic (keyword whitelist, source tier). Cost = 0 but quality ↓ a lot.
3. Fall back to a **cheap remote LLM** (e.g. `gpt-4o-mini` or `claude-3-haiku`). Cost slightly ↑ but quality preserved.

## Decision

**Chained fallback: Qwen → cheap remote LLM → abort.**

`analysis/` defines a `FilterChain` with ordered tiers:

```python
class FilterChain:
    tiers: list[FilterTier]  # [QwenTier, CheapRemoteTier]

    async def score(self, news, assets):
        for tier in self.tiers:
            try:
                return await tier.score(news, assets)
            except TierUnavailableError:
                logger.warning("filter_chain.tier_failed", tier=tier.name)
                continue
        raise FilterChainExhausted
```

If `FilterChainExhausted` propagates, the orchestrator aborts the tick and Telegram-alerts.

A telemetry log line and a Telegram alert fire the **first** time fallback engages within a window (so we know Qwen is unhappy without spamming).

## Consequences

**Positive**:
- The system continues to function when Qwen is down — at extra cost but with comparable quality.
- The cap ([`0015-llm-cost-cap.md`](0015-llm-cost-cap.md)) protects us from unlimited fallback cost: it counts both `purpose='filter'` (when fallback fires) and `purpose='signal_gen'`.
- The chain pattern naturally extends — adding a third tier (e.g. another local model) is config-only.

**Negative**:
- Two implementations to maintain (Qwen adapter + cheap-remote adapter). Acceptable; both are thin HTTP clients.
- Quality of the cheap remote LLM has not been measured against Qwen yet.

## Cost accounting

Both tiers write to `llm_calls`:

```sql
INSERT INTO llm_calls (model, purpose, prompt_tokens, completion_tokens, cost_usd)
VALUES ('qwen2.5:7b', 'filter', 320, 60, 0.00);

INSERT INTO llm_calls (model, purpose, prompt_tokens, completion_tokens, cost_usd)
VALUES ('gpt-4o-mini', 'filter', 320, 60, 0.00012);
```

The cap query in `analysis/CostTracker` sums across both. The dashboard breaks down spend by `model` and `purpose`.

## What this rules out

- Skipping the filter when Qwen is down. We never let raw news flow to the strong LLM unfiltered — that would risk torching the cost cap in one tick.
- Hand-crafted keyword fallback. We considered it; not enough signal for the complexity.

## When to flip

If Qwen quality on real news (Gate 2 in [`../architecture/risks.md`](../architecture/risks.md)) turns out poor, we promote the cheap remote LLM to primary. The chain pattern accommodates this — we just reorder `tiers`.

## Related

- [`0015-llm-cost-cap.md`](0015-llm-cost-cap.md)
- [`../architecture/component-diagrams/analysis.md`](../architecture/component-diagrams/analysis.md)
- [`../architecture/risks.md`](../architecture/risks.md)
