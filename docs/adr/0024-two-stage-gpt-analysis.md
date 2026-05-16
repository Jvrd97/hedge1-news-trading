# ADR-0024: Two-stage GPT analysis — classifier + synthesizer

- **Status**: Accepted
- **Date**: 2026-05-16
- **Supersedes parts of**: [ADR-0023](0023-llm-outputs-absolute-tp-sl-prices.md) — the LLM still emits absolute prices, but the call structure changes from one-per-news to two-stage (one-per-news classifier + one-per-asset-per-tick synthesizer)

## Context

In ADR-0023 the analysis pipeline made one LLM call per news item: the strong model received `(news, quote)` and emitted `TradeSignal` with absolute prices. That had three weaknesses once a tick processed many news items:

1. **Cost.** Every news item — even ones obviously redundant with each other — paid for a full GPT-grade signal call.
2. **Position thrashing.** Two news items about the same event produced two signals on the same asset, racing through risk/execution.
3. **No technical context.** The signal call only saw the live quote — not the recent OHLC or indicators that a human analyst would consult.

The orchestrator already had a stable `tick_id` from `orchestrator_runs`, and the classifier slice ([split 1/3](../../issues/closed/signal-epic-binding-classifier-stage.md)) gave us a cheap per-news routing model. The prices slice ([split 2/3](../../issues/closed/prices-intraday-and-indicators.md)) added hourly OHLC and indicator math. That made a two-stage architecture cheap to add.

## Decision

**Analysis is two stages, with different models and different idempotency keys.**

### Stage 1 — classifier (per news)

- Model: `gpt-4o-mini`. Cheap, fast, routing-only.
- Input: news title + snippet.
- Output: one of `{US500, GOLD, OIL_CRUDE, NONE}` plus a `(direction, confidence)` pair.
- Persistence: one `news_classifications` row per news, `UNIQUE(news_id)`. No signals.

### Stage 2 — synthesizer (per asset per tick)

- Model: `gpt-5.5` (pinned per `MEMORY.md::project_openai_model_choice`). Strong, expensive.
- Input: the per-asset pack of stage-1 classifications (title + snippet + classifier verdict for each news) **plus** the live Capital.com quote, the last 24 `HOUR` OHLC bars, RSI(14), SMA(20).
- Output: `(direction ∈ {BUY, SELL, NONE}, confidence, entry_price_estimate, take_profit_price, stop_loss_price, rationale)` — absolute prices per ADR-0023.
- Persistence: one `asset_synthesis` row per `(tick_id, asset)`, `UNIQUE(tick_id, asset)`. When `direction ∈ {BUY, SELL}`, a `signals` row is also written and linked via `asset_synthesis.signal_id`. On `NONE` no signal is written.

### Orchestration

```
classifier-loop  (per news in tick): writes news_classifications
        |
        v
group classifications by asset (in-memory map kept by the orchestrator)
        |
        v
synthesizer fan-out (per asset with non-empty pack):
    quote = capital_client.get_quote(epic)
    bars  = prices.get_history(epic, "HOUR", 24)
    rsi   = prices.rsi(bars.closes, 14)
    sma   = prices.sma(bars.closes, 20)
    synth = analysis.synthesize_for_asset(...)
    if synth.direction in (BUY, SELL):
        write asset_synthesis + signals row
        progress.record_synth_signal(...)
```

- Per-asset failure isolation: one asset's failure (quote 5xx, LLM timeout, persistence error) must not abort the others. Failures roll back the shared session and emit a `critical_alert` log line.
- The synthesizer is the **only** producer of `signals` rows. The stage-1 classifier never writes signals.
- The orchestrator never imports the broker client into `analysis/` — the quote is passed in as a `shared/dto/quote.py::Quote` value, holding ADR-0003.

### Idempotency

- Stage 1: `UNIQUE(news_id)` on `news_classifications` — `IntegrityError` on re-classification is caught and treated as success.
- Stage 2: `UNIQUE(tick_id, asset)` on `asset_synthesis` — re-running a tick does not duplicate synthesizer rows or signals.

### Cost accounting

Both stages emit `llm_calls` rows where appropriate; the daily cost cap (ADR-0015) caps total spend across filter + classifier + synthesizer. `gpt-5.5` cost is tracked on the `asset_synthesis.cost_usd` column for per-stage attribution and on `llm_calls` for budget summing.

## Consequences

**Positive**

- A tick with N news on the same asset pays for N cheap classifier calls + 1 strong synthesizer call, instead of N strong signal calls.
- The synthesizer sees the full per-asset news context — it can weigh corroborating vs. contradicting items, instead of deciding from a single headline.
- At most one signal per asset per tick, which removes a class of execution races.
- The synthesizer sees indicators and recent OHLC alongside the live quote — it can disagree with stale or contradictory news.

**Negative**

- Two prompts and two cassettes to maintain.
- Synthesizer fan-out depends on a working Capital.com session (for the quote) — when broker creds are absent the stage is skipped, same as Phase 3.
- The classifier-to-synthesizer hand-off is in-memory; a process crash mid-tick discards the per-asset map. That is acceptable: the next tick re-classifies any news still in the unanalyzed set, and the synthesizer is idempotent per `(tick_id, asset)`.

## What this rules out

- A single one-shot LLM call per news for the trade signal — superseded.
- Cross-tick aggregation of news (a synthesizer call combining news across multiple ticks). The boundary is one tick; idempotency keys are `(tick_id, asset)`.

## Related

- [ADR-0003](0003-strict-module-api.md) — analysis/ stays free of broker imports.
- [ADR-0013](0013-llm-filter-fallback-chain.md) — Qwen filter fallback chain still gates every news item before classification.
- [ADR-0015](0015-llm-cost-cap.md) — daily cost cap sums across filter + classifier + synthesizer.
- [ADR-0023](0023-llm-outputs-absolute-tp-sl-prices.md) — absolute-price emission, now done by the synthesizer.
- `issues/closed/signal-epic-binding-classifier-stage.md` (split 1/3).
- `issues/closed/prices-intraday-and-indicators.md` (split 2/3).
- `issues/closed/synthesizer-stage-and-adr.md` (split 3/3 — this slice).
