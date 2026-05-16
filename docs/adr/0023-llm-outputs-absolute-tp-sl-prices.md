# ADR-0023: LLM outputs absolute TP/SL/entry prices, not percentages

- **Status**: Accepted (call structure superseded by [ADR-0024](0024-two-stage-gpt-analysis.md); the absolute-price contract still holds)
- **Date**: 2026-05-14
- **Supersedes**: none
- **Supersedes parts of**: none (extends the issue-3 signal contract)
- **Superseded in part by**: [ADR-0024](0024-two-stage-gpt-analysis.md) — the LLM that emits absolute prices is now the stage-2 synthesizer, called once per asset per tick, not once per news.

## Context

In issue 3 the GPT-4o adapter emitted a `TradeSignal` with **percentage** fields:
`entry_offset_pct`, `take_profit_pct`, `stop_loss_pct`. The signal simply landed
in the `signals` table — nothing downstream consumed it.

Issue 4 wires Phase 3: `risk -> execution -> Capital.com POST /positions`.
Capital.com's order API takes **absolute** `stopLevel` and `limitLevel` prices,
not percentages. Something has to convert "1.5% take-profit" into an absolute
price, and that conversion needs a reference price (the current quote).

Two placements for that arithmetic were considered:

1. **Downstream code computes absolute prices from pct + quote.** `risk/` (or
   `execution/`) multiplies `entry_price * (1 + take_profit_pct/100)`, picks the
   sign by direction, etc. — Rejected: the LLM already reasons about price
   targets in its head; forcing it to express them as percentages and then
   re-deriving them mechanically loses information and adds a fragile arithmetic
   layer that has to re-decide BUY vs SELL sign conventions.
2. **The LLM emits absolute prices directly, given the live quote in its
   prompt.** — Chosen.

## Decision

**The orchestrator fetches a fresh Capital.com quote before the analysis call,
and the LLM emits absolute prices.**

- Phase 2 of `run_hourly_chain` calls `CapitalClient.get_quote(epic)` once per
  tick and passes the resulting `Quote` into `analysis.score_and_analyze(news,
  quote)`. `analysis/` never imports the broker client — the quote is typed via
  the framework-free `src/shared/dto/quote.py::Quote` (ADR-0003 holds).
- The OpenAI prompt includes the live `bid / ask / mid / fetched_at`. The
  `TradeSignal` json_schema now **requires** `entry_price_estimate`,
  `take_profit_price`, `stop_loss_price` as absolute numbers.
- `quote_fetched_at` is stamped onto the parsed signal post-hoc from the quote —
  the LLM does not emit it, same pattern as `clamped`.
- The percentage columns (`entry_offset_pct`, `take_profit_pct`,
  `stop_loss_pct`) are **retained** as informational metadata. They are still
  emitted and still clamped by `clamp_signal()`. Dropping them is a future
  decision, not part of this slice.
- The absolute price fields are **not** clamped — there is no asset-independent
  valid range. `risk/` validates them in slice 4c: take-profit on the
  profitable side, stop-loss on the loss side, both beyond the broker's
  `min_distance` dealing rule.

Schema: migration `0009_signals_abs_prices` adds `take_profit_price`,
`stop_loss_price`, `entry_price_estimate`, `quote_fetched_at` (all nullable)
plus `processed_at` to the `signals` table.

## Consequences

- The OpenAI integration cassette must be re-recorded with the new required
  fields; existing analysis cassettes were updated in the same slice.
- Phase 2 now depends on a working Capital.com session. With no broker creds
  configured, Phase 2 is skipped (`phase2_skipped_no_capital_creds`) — analysis
  cannot run without a quote.
- `signals` rows created before migration 0009 have `NULL` absolute prices; all
  read DTOs and the dashboard treat the price fields as nullable.
- `risk/` (4c) consumes absolute prices directly and is freed from percentage
  arithmetic and sign-convention logic.

## Related

- [ADR-0003](0003-strict-module-api.md) — `analysis/` stays free of broker
  imports; the quote crosses the boundary as a `shared/dto` value.
- [ADR-0019](0019-shared-clients-for-multi-consumer-externals.md) — `get_quote`
  lives on the shared `CapitalClient`.
- `issues/PRD-issue-4-execution-vertical.md`,
  `issues/slice-1-issue-4b-quote-driven-llm-absolute-prices.md`.
