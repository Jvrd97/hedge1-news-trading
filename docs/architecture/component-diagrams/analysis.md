# Component: `analysis/`

> C4 Level 3: internals of the LLM analysis module.
> See [`../container-diagram.md`](../container-diagram.md) for the module roster.

## Responsibility

`analysis/` owns the `signals` and `llm_calls` tables. It is the only module allowed to call an LLM. It exposes:
- `score_and_analyze(news_ids)` for the orchestrator (the main pipeline)
- read methods for `risk/`, `performance/`, `notifier/`, `dashboard/`

It enforces the LLM cost cap ([`../../adr/0015-llm-cost-cap.md`](../../adr/0015-llm-cost-cap.md)) and runs the filter fallback chain ([`../../adr/0013-llm-filter-fallback-chain.md`](../../adr/0013-llm-filter-fallback-chain.md)).

## Diagram

```mermaid
C4Component
    title analysis/ — internal components

    Container_Boundary(analysis, "analysis/") {
        Component(svc, "AnalysisService", "Public Protocol API: score_and_analyze, get_signal, list_signals_for_dashboard")
        Component(filter_chain, "FilterChain", "Qwen → cheap remote LLM → abort. Per (news, asset) Qwen score.")
        Component(prompter, "PromptBuilder", "Composes news + price context (last 150 OHLC + current bar) + similar past news for the strong LLM call")
        Component(strong_caller, "StrongLLMCaller", "Single OpenAI/Anthropic call, JSON mode, schema-validated output")
        Component(cost_tracker, "CostTracker", "Inserts llm_calls row; raises LLMBudgetExceededError if cap hit")
        Component(repo, "SignalsRepo", "asyncpg writes to signals (UNIQUE(news_id, asset))")
    }

    Component_Ext(news, "news/")
    Component_Ext(market, "market/")
    Component_Ext(qwen_ext, "Qwen (Ollama)", "External service")
    Component_Ext(strong_ext, "Strong LLM API", "OpenAI / Anthropic")
    Component_Ext(cheap_ext, "Cheap remote LLM", "OpenAI 4o-mini fallback")
    ContainerDb_Ext(pg, "PostgreSQL", "signals, llm_calls")

    Rel(svc, filter_chain, "score(news, asset_universe) -> dict[Asset, float]")
    Rel(filter_chain, qwen_ext, "primary attempt", "HTTP")
    Rel(filter_chain, cheap_ext, "fallback attempt", "HTTPS")
    Rel(filter_chain, cost_tracker, "record per call (cost = 0 for Qwen, > 0 for fallback)")
    Rel(svc, prompter, "build_prompt(news, asset, ohlc_context, similar_news)")
    Rel(prompter, news, "find_similar(news_id)", "Protocol")
    Rel(prompter, market, "get_recent_ohlc(asset, n=150)", "Protocol")
    Rel(svc, strong_caller, "for each (news, asset) above relevance threshold")
    Rel(strong_caller, strong_ext, "POST /messages or /chat/completions", "HTTPS")
    Rel(strong_caller, cost_tracker, "record llm_calls row")
    Rel(cost_tracker, pg, "INSERT llm_calls; SELECT SUM(cost_usd) WHERE day = today")
    Rel(svc, repo, "INSERT signals (UNIQUE(news_id, asset))")
    Rel(repo, pg, "writes")
```

## Filter chain

Implemented in `src/analysis/services/filter_chain.py`:

```python
class FilterChain:
    """Try local Qwen; on failure, try cheap remote; if both fail, abort."""

    async def score(
        self, news: NewsItem, assets: list[Asset]
    ) -> dict[Asset, float]:
        for tier in self._tiers:  # [QwenTier, CheapRemoteTier]
            try:
                return await tier.score(news, assets)
            except TierUnavailableError:
                logger.warning("filter_chain.tier_failed", tier=tier.name)
                continue
        raise FilterChainExhausted
```

`QwenTier.cost_per_call = 0.0`. `CheapRemoteTier.cost_per_call > 0` (token-based).

The cap ([`../../adr/0015-llm-cost-cap.md`](../../adr/0015-llm-cost-cap.md)) applies to the sum of `llm_calls.cost_usd` per day/month, including both `purpose='filter'` (when fallback fires) and `purpose='signal_gen'`.

## Strong LLM call

- One call per `(news, asset)` pair where `qwen_relevance_score ≥ ANALYSIS_RELEVANCE_THRESHOLD` (default 0.3).
- JSON mode / structured output enforced; output Pydantic model:
  ```python
  class StrongLLMSignal(BaseModel):
      direction: Direction       # UP / DOWN / NEUTRAL
      horizon: Horizon           # 1D / 3D / 7D
      confidence: float          # [0, 1]
      reasoning: str             # for human review on dashboard
  ```
- The prompt includes: full news text, source + published_at, asset symbol, last 150 daily OHLC + current bar, top-K (K=3) most similar past news with their realised outcomes (if `signal_outcomes` rows exist for them).

## Cost tracker

Every LLM call (filter or signal) writes one `llm_calls` row before returning. On every call's entry, `CostTracker.assert_under_cap()` runs:

```sql
SELECT COALESCE(SUM(cost_usd), 0)
FROM llm_calls
WHERE created_at >= date_trunc('day', now() at time zone 'utc');
```

If `>= LLM_DAILY_CAP_USD` → `raise LLMBudgetExceededError`. The orchestrator catches this at the top of the chain, alerts via Telegram, and exits.

## Signal write

`UNIQUE(news_id, asset)` on `signals`. Re-running the chain on the same news set is idempotent: insert-or-skip; the second-run's strong LLM call is **avoided** by checking existence first (`analysis/` calls `repo.exists(news_id, asset)` before any LLM cost).

## What `analysis/` does NOT do

- It does **not** decide whether to trade. It only emits the LLM's belief. `risk/` decides.
- It does **not** read or write trades, positions, or any portfolio state.
- It does **not** know which signals were "good" — that's `performance/`.
