# Pipeline live feed — per-item progress + unbounded unanalyzed-news run

**Type**: AFK
**Blocked by**: nothing (builds on the current `current_api` switch — that work must land first)
**Estimated**: M–L (touches orchestrator progress, module API, HTTP DTO, frontend)
**Source**: chat 2026-05-15 — feature request after the GDELT → Currents API migration

## Problem

Today the pipeline UI (`PipelineProgress.tsx`) shows only an aggregate: phase label,
`done/total`, signal count, a bar. Two gaps:

1. **`total` is wrong / capped.** Phase 2 reads `list_recent_news(session, limit=_ANALYSIS_LIMIT)`
   with `_ANALYSIS_LIMIT = 50`. `score_and_analyze` internally skips already-analyzed news
   (`repo.has_analysis(news_id)`), so the `done/total` counter walks already-processed rows and
   the run is capped at 50. The user wants: **process every unanalyzed news item, no cap**, and
   `total` = the real count of news still lacking analysis. The pipeline already reads from the DB
   (not a re-fetch per run) — Phase 1 fetches new news once via `fetch_and_store_capi`, Phase 2
   analyses what's in the table — so only the cap + counter semantics change, not the data flow.

2. **No per-item visibility.** While the pipeline runs, the user wants to see at the bottom of the
   page *which* news item is being processed right now — its title / text — and its result
   (a signal with direction + confidence, or "irrelevant" / rejection reason) as soon as it's known.

Also: `PHASE_LABEL.fetching_news` in `PipelineProgress.tsx` still says "Fetching news from GDELT…" —
stale after the Currents API migration. Cheap fix, fold in here or into the current_api commit.

## Where the backend logic lives (current state)

- **`backend/src/orchestrator/services.py` → `run_hourly_chain()`** — the pipeline itself.
  - Phase 1 (news fetch): `await fetch_and_store_capi(session)`.
  - Phase 2 (analysis): `news_list = await list_recent_news(session, limit=_ANALYSIS_LIMIT)`, then
    `for epic in _SPY_EPIC: for news_item in news_list: analysis_svc.score_and_analyze(news_item, quote)`.
    `progress.set_total(len(news_list))` + `progress.increment(...)` per item.
  - Phase 3 (risk → execution): `_run_phase3`, drives `analysis_svc.list_unprocessed_signals`.
- **`backend/src/orchestrator/progress.py`** — in-memory `ProgressState` dataclass
  (`running / phase / done / total / signals_created / error / started_at / finished_at`).
  Mutated by `start / set_phase / set_total / increment / finish / fail`. Read by `snapshot()`.
- **`backend/src/analysis/services.py` → `score_and_analyze`** — `repo.has_analysis(news_id)` is the
  "already analyzed" check; "analyzed" = the news row has ≥1 `llm_calls` row.
- **`backend/src/dashboard/router.py`** — `GET /api/orchestrator/progress` → `ProgressResult`;
  `POST /api/orchestrator/run-hourly-chain` triggers a background run.
- **`backend/src/dashboard/dtos.py`** / `ProgressResult` in `router.py` — the HTTP shape.
- **Frontend**: `frontend/src/api/signals.ts` (`usePipelineProgressQuery`, 3s poll),
  `frontend/src/components/PipelineProgress.tsx` (the bar), used on `SignalsPage.tsx` + `AiPage.tsx`.

## Desired behaviour

- Phase 2 processes **all** news lacking analysis — `_ANALYSIS_LIMIT` removed from the analysis path
  (keep a sane safety ceiling only if grilling decides one is needed).
- `progress.total` = count of unanalyzed news at run start; `done` counts only genuinely-processed
  items, so the bar fills `0 → N` over the run and the next hourly tick starts fresh on whatever
  arrived since.
- `ProgressState` carries a **live feed**: the current item + a tail of recently finished items,
  each with `news_id`, `title`, `snippet` (truncated), and `result` (signal direction + confidence,
  or `irrelevant` / rejection reason).
- Frontend renders this feed below the bar — newest at the top — updating as the run progresses.

## Open design decisions (resolve in `/grill-me` before coding)

1. **"Unanalyzed news" query ownership.** "Analyzed" = has an `llm_calls` row — `llm_calls` is
   `analysis`'s table, `news` is `news`'s table. A `news LEFT JOIN llm_calls` crosses module
   boundaries (ADR-0003). Where does `list_unanalyzed_news` / `count_unanalyzed_news` live —
   `analysis` module API, `news` module API, or orchestrator-level composition? No SQL across a
   foreign module's tables.
2. **`total` granularity.** Phase 2 loops `_SPY_EPIC` (3 epics) × news. `score_and_analyze` skips
   after the first epic analyses a news item, so each news is effectively analyzed once (against
   whichever epic's quote came first). Is `total` = news count, or `epics × news`? Is the
   per-epic loop even still wanted, or should analysis run once per news? (Possible latent bug.)
3. **Result payload in the feed.** Just the signal (direction/confidence), or also the Phase-3
   risk outcome (intent created / rejected + reason)? Phase 2 and Phase 3 are separate loops —
   a news→signal→trade result isn't known within Phase 2.
4. **Transport.** Keep the existing 3s React Query poll (simple, consistent with the rest of the
   app — "сразу" becomes "within 3s"), poll faster while `running`, or introduce SSE/WebSocket?
   Whole frontend is currently poll-based.
5. **Feed size.** Current item only, or a tail of the last N processed? `ProgressState` is
   in-memory and resets on restart (ADR-0016) — bounded ring buffer, pick N.
6. **Concurrency.** `ProgressState` is a module global mutated mid-run. A long unbounded run +
   3s polling is fine, but confirm no surprise with the advisory-lock single-run guarantee.

## Rough layer sketch (refine after grilling)

- **Service**: `orchestrator/progress.py` — extend `ProgressState` with the feed (current + ring
  buffer of finished items); `set_current(item)` / `finish_item(item, result)` helpers.
- **Service**: `orchestrator/services.py` — Phase 2 drives the unanalyzed-news list (no cap),
  pushes current item + result into `progress` around each `score_and_analyze`.
- **Service / API**: new `list_unanalyzed_news` + `count_unanalyzed_news` behind whichever module
  API decision #1 picks.
- **API (HTTP/DTO)**: extend `ProgressResult` + `dashboard/dtos.py` with the feed shape.
- **UI**: extend `PipelineProgress.tsx` (or a sibling `PipelineFeed.tsx`) to render the feed;
  extend the `PipelineProgress` TS type in `api/signals.ts`; fix the stale `PHASE_LABEL` GDELT text.
- **Tests** (TDD): orchestrator integration — a run with K unanalyzed news sets `total = K`,
  walks all K, populates the feed with per-item results; `/api/orchestrator/progress` carries the
  feed; frontend snapshot of the feed component.

## Acceptance (provisional — finalise after grilling)

- [ ] Phase 2 processes every unanalyzed news item in a run; no 50-item cap on the analysis path.
- [ ] `progress.total` = unanalyzed-news count at run start; `done` reaches `total` on a clean run.
- [ ] `GET /api/orchestrator/progress` returns a per-item feed: `news_id`, `title`, `snippet`,
      `result` for the current item and a tail of finished items.
- [ ] Browser: during a run the page shows, below the bar, which news is being processed and its
      result, updating live.
- [ ] `PipelineProgress.tsx` no longer mentions GDELT.
- [ ] No SQL across a foreign module's tables; cross-module access stays on the module API (ADR-0003).
