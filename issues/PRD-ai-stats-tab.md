# PRD: AI Stats Tab — Qwen/GPT call observability

**Status**: Draft
**Date**: 2026-05-14
**Source**: `/grill-me` session, 2026-05-14 (10 branches)
**Related**: ADR-0003 (strict module API), ADR-0011 (per-step transactions), ADR-0016 (logs-only observability)

## Problem Statement

The hourly chain runs Qwen relevance filtering then GPT-4o signal generation, but the only persisted artifact is the `llm_calls.decision` string (`relevant` / `irrelevant` / `signal` / `none` / `qwen_down_fail_closed` / `budget_exceeded` / `openai_error`). The raw Qwen confidence score is computed, compared against the threshold, then discarded. The raw model output is never stored. There is no notion of a "pipeline run" in the database — cron-triggered and manual "Run pipeline" clicks interleave with no way to group calls back to one execution. Result: zero control over LLM behaviour. You cannot see *how confident* Qwen was, *what GPT literally returned*, or *which run produced what* — only after-the-fact binary verdicts with no drill-down.

## Solution

Widen the `llm_calls` persistence path (one additive migration) to capture `run_id`, raw Qwen `qwen_confidence`, and a universal `raw_response` JSONB; thread a `run_id` UUID through `run_hourly_chain` → `analysis_service_cm` → `score_and_analyze` → all `record_llm_call` sites; add a happy-path `logger.info` per LLM outcome so progress is visible live in the Logs tab, not only after-the-fact in the DB. Surface it via an "AI" dashboard tab with a Runs/Timeline toggle over a shared drill-down table: Runs mode lists pipeline executions grouped by `run_id` with per-run decision counts; Timeline mode applies a rolling `[24h][7d][30d][All]` filter with a summary block (decision counts + qwen confidence min/avg/max + borderline counter). The drill-down table renders each `llm_call` with a clickable news link, decision, confidence, tokens, cost, and an expandable row showing both a formatted UI view and the raw JSON. Server-side limit + "Load more" pagination. No Valkey — straight DB reads through `analysis/api.py` per ADR-0003.

## User Stories

- As a solo dev, I want a nullable `run_id` UUID column on `llm_calls`, generated once in `run_hourly_chain` and threaded through every `record_llm_call`, so that calls can be grouped back to the pipeline execution that produced them — cron and manual triggers no longer interleave indistinguishably.
- As a solo dev, I want no separate `runs` table — per-run start/end/duration is derived from `min/max(created_at)` and counts from `GROUP BY run_id` — so that run grouping costs exactly one nullable column.
- As a solo dev, I want a nullable `qwen_confidence Numeric(5,4)` column on `llm_calls` populated with the raw Qwen relevance score (NULL for GPT rows), so that I can distinguish `irrelevant @ 0.58` (borderline, threshold maybe too high) from `irrelevant @ 0.04` (clearly junk) and tune `qwen_relevance_threshold` from data instead of guessing.
- As a solo dev, I want a universal nullable `raw_response JSONB` column on `llm_calls` populated for *all* rows — GPT's emitted signal JSON and Qwen's `{relevant, confidence}` — so that I see the literal model output before our parsing/clamping, and can catch a Qwen row whose JSON we silently swallowed.
- As a solo dev, I want all three new columns added in one reversible migration `0008_llm_calls_run_and_confidence` (never editing applied migration 0003), all nullable so existing rows are valid post-migration.
- As a solo dev, I want `analysis/repo.py::record_llm_call` to accept `run_id`, `qwen_confidence`, and `raw_response` params, and a new `LLMCallWithNews` dataclass joining `llm_calls` to `news` (the sanctioned cross-module join), so that the drill-down table has news title + url per call.
- As a solo dev, I want repo functions for: list calls filtered by `run_id` or by rolling period with `limit`+`offset`; per-run summaries (run_id, min/max created_at, counts per decision, total cost); and a period summary (decision counts + qwen confidence min/avg/max + borderline count), so that all three AI-tab views are one query each.
- As a solo dev, I want these repo functions exposed only through `analysis/api.py` (Protocol + `__all__`) so that `dashboard/` never queries `llm_calls` directly (ADR-0003).
- As a solo dev, I want `orchestrator/services.py::run_hourly_chain` to generate `run_id = uuid4()` at run start and pass it into `analysis_service_cm`, so that the CLI-triggered `hedge1-cli hourly-chain` and the HTTP-triggered run both produce grouped calls automatically.
- As a solo dev, I want `analysis/services.py` to emit a `logger.info` on *every* LLM outcome — happy paths (`relevant` / `irrelevant` / `signal` / `none`) included, not just the existing failure-path warnings — so that pipeline progress is visible line-by-line in the Logs tab during a run, with news title + decision + confidence (not PII, ADR-0016 holds).
- As a solo dev, I want the `score_and_analyze` Protocol signature and `analysis_service_cm` to accept `run_id` so that the call grouping is wired through the existing module API rather than a side channel.
- As a solo dev, I want a dashboard `GET /api/llm/runs` endpoint returning per-run summaries (newest first) so that the AI tab Runs mode can list executions.
- As a solo dev, I want a dashboard `GET /api/llm/calls` endpoint accepting either `run_id` or rolling `period` (`24h`/`7d`/`30d`/`all`) plus `limit` + `offset`, returning `LLMCallWithNews` rows newest-first, so that the shared drill-down table is fed the same way in both modes.
- As a solo dev, I want a dashboard `GET /api/llm/stats` endpoint accepting a rolling `period`, returning decision counts + qwen confidence min/avg/max + borderline count (calls within ±0.05 of the threshold), so that the Timeline summary block is one fetch.
- As a solo dev, I want new Pydantic DTOs in `dashboard/dtos.py` for run summary, call-with-news, and period stats, so that domain rows are never returned raw.
- As a solo dev, I want an "AI" tab in the frontend nav with a `Runs / Timeline` toggle so that per-run control and historical-period control share one tab.
- As a solo dev, I want Runs mode to list pipeline runs (time · duration · relevant/irrelevant/signal counts · total cost), newest first, with a click expanding into the shared drill-down table filtered to that `run_id`.
- As a solo dev, I want Timeline mode to expose a rolling `[24h][7d][30d][All]` filter, a summary block (decision counts + qwen confidence min/avg/max + borderline counter), and the same shared drill-down table filtered to that period.
- As a solo dev, I want the shared drill-down table to render each `llm_call` as a row: news title (clickable `<a target="_blank">`, reusing the existing NewsTable link pattern), model, decision, confidence, tokens, cost.
- As a solo dev, I want each drill-down row expandable (discriminated-union `expandedRowId` state) revealing both a formatted UI view of the structured fields (GPT: asset/direction/confidence/TP/SL/reasoning as labelled fields; Qwen: relevant/confidence) and, stacked below it, the raw JSON in a `<pre>` block.
- As a solo dev, I want the drill-down table to use server-side `limit` (default 100) + a "Load more" button rather than numbered pagination or infinite-scroll, so that log-like data is browsed chronologically with explicit, predictable loading.
- As a solo dev, I want the AI tab to auto-refresh by polling (consistent with the other tabs), faster while a run is active, so that I watch a run fill in live.

## Acceptance Criteria

- [ ] Migration `0008_llm_calls_run_and_confidence` applies and downgrades cleanly; adds `run_id UUID NULL`, `qwen_confidence Numeric(5,4) NULL`, `raw_response JSONB NULL` to `llm_calls`; migration 0003 is untouched
- [ ] Existing pre-migration `llm_calls` rows remain valid after upgrade (all three new columns NULL) — they are invisible in Runs mode (no `run_id`) and visible in Timeline mode without confidence/raw
- [ ] One `hedge1-cli hourly-chain` run writes `llm_calls` rows that all share a single non-null `run_id`; a second run produces a distinct `run_id`
- [ ] Qwen-path `llm_calls` rows have non-null `qwen_confidence` matching the raw score the adapter returned; GPT-path rows have `qwen_confidence` NULL
- [ ] Every `llm_calls` row (Qwen and GPT) has a non-null `raw_response` JSONB containing the literal model output
- [ ] `analysis/services.py` emits a `logger.info` for each LLM outcome including the happy paths (`relevant`, `irrelevant`, `signal`, `none`), visible in the Logs tab during a run
- [ ] `dashboard/` does not import or query `llm_calls` / `analysis.models` / `analysis.repo` directly — all access via `analysis/api.py` (ADR-0003)
- [ ] `GET /api/llm/runs` returns per-run summaries newest-first (run_id, started_at, finished_at derived from min/max created_at, decision counts, total cost)
- [ ] `GET /api/llm/calls?run_id=<uuid>` returns that run's calls with news title + url; `GET /api/llm/calls?period=7d&limit=100&offset=0` returns rolling-window calls newest-first; `offset` advances the window for "Load more"
- [ ] `GET /api/llm/stats?period=7d` returns decision counts + qwen confidence min/avg/max + borderline count (within ±0.05 of `qwen_relevance_threshold`)
- [ ] Invalid `period` value returns 400; `period=all` returns unbounded history
- [ ] Browser shows an "AI" nav tab with a working `Runs / Timeline` toggle
- [ ] Runs mode lists runs newest-first; clicking a run expands the shared drill-down table filtered to that `run_id`
- [ ] Timeline mode `[24h][7d][30d][All]` filter drives both the summary block and the drill-down table
- [ ] Drill-down rows expand to show a formatted field view + raw JSON `<pre>`; news title is a clickable link opening in a new tab
- [ ] "Load more" appends the next page; Runs-mode runs (≤50 calls) fit without paging
- [ ] AI tab auto-refreshes via polling, faster while a run is active
- [ ] `cd backend && uv run pytest -q` — all tests green (TDD: failing test → impl → refactor for repo aggregation + endpoints)
- [ ] `cd backend && uv run mypy --strict src/` — clean
- [ ] `cd backend && uv run ruff check src/ tests/` — clean
- [ ] `cd frontend && bun run typecheck` — clean
- [ ] No new `# type: ignore` without inline justification comment

## Out of Scope

- Valkey / Redis caching — explicitly ruled out; straight DB reads are sufficient at this volume.
- A separate `runs` table with run-level metadata (trigger source, error, persisted duration) — run data is derived from `GROUP BY run_id`; revisit only if run-level metadata is later needed.
- Calendar-aligned period filters (this-week, this-month) — rolling windows only.
- A qwen-confidence histogram with bucketed bars — Timeline summary ships min/avg/max + borderline counter; histogram is a possible phase 2.
- The GPT-prompt asset mismatch (news about S&P 500 → GPT emits `USDJPY`) — observed during grilling, tracked separately; this PRD only makes it *visible*, it does not fix the prompt.
- Project-wide "log everything everywhere" convention — out of scope; this PRD adds happy-path logging to `analysis/services.py` only.
- News-link rendering fixes — links already work (NewsTable/SignalsTable use the `<a>` pattern); the AI tab reuses that pattern, nothing to repair.

## Notes / Risks

- **Merge ordering with slice 4b.** Issue 4b (quote-driven LLM, absolute TP/SL) modifies the same files this PRD touches: `analysis/services.py`, `analysis/api.py`, `orchestrator/services.py`. Not a *design* conflict, but a real merge-conflict risk. Recommended: land 4b first (it changes the `score_and_analyze` signature to take `quote`), then this PRD threads `run_id` through the post-4b signature. If this lands first, 4b rebases.
- A pipeline run that produces zero `llm_calls` (all news already analyzed, or GDELT failed with no unprocessed news) has no `run_id` rows and is therefore invisible in Runs mode — accepted limitation.
