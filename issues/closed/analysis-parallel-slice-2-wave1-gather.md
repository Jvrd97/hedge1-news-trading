# Analysis Parallel — Slice 2: Wave 1 gather (filter+classify) + semaphores + ProgressCounters

**Type**: AFK
**Blocked by**: [analysis-parallel-slice-1-sessionmaker-and-outcome]
**Estimated**: M
**PRD**: `issues/PRD-analysis-async-parallelization.md`

## Goal of this slice

Replace the sequential `for news in unanalyzed: await filter_and_classify(news)` loop with a single `asyncio.gather` wave bounded by provider semaphores. Stage 2 (synth) is **still sequential** in this slice — wave 2 parallelization lands in slice 3. End-to-end visible result: a tick with N=20 unanalyzed news has stage-1 wall-time close to the slowest news, not the sum.

## Vertical Slice Layers

- [ ] **Concurrency primitives**: module-level `asyncio.Semaphore(openai_concurrency)` and `asyncio.Semaphore(qwen_concurrency)` constructed lazily from settings. Env vars `ANALYSIS_OPENAI_CONCURRENCY` (default 8) and `ANALYSIS_QWEN_CONCURRENCY` (default 4) added to `backend/src/shared/config` (or equivalent settings module).
- [ ] **Adapters**: Qwen filter, GPT-4o-mini filter-fallback, GPT-4o-mini classifier adapters acquire the right semaphore around the `httpx` call. Single helper / decorator preferred over inline `async with` at every call site.
- [ ] **Service**: `AnalysisServiceImpl.run_filter_and_classify_wave()` (or whatever the current name is) becomes a single `gather(*[self._filter_and_classify_one(n, counters) for n in unanalyzed])`. No `return_exceptions=True` — coroutines never raise on LLM-class errors (guaranteed by slice 1 error matrix). Short-circuit on `Outcome.filtered_out` happens inside the coroutine so an irrelevant news does not occupy a classifier slot.
- [ ] **Progress reporter**: new `ProgressCounters` dataclass with atomic `started`, `completed`, `failed` and a derived `in_flight` property. Wave 1 increments `started` on coroutine entry and `completed` / `failed` on exit. The per-item `set_current` / `finish_item` APIs the old code used for wave 1 are removed. Existing UI consumer of the progress endpoint is updated to render counters (`Stage 1: 34/50 ok, 2 failed, 14 in flight`).
- [ ] **Module API / DTO**: progress DTO returned by the dashboard router widened to carry `wave1: { started, completed, failed, in_flight }`. Old `current_item` field for stage 1 removed (hard cutover per PRD).
- [ ] **Orchestrator**: `_run_phase2` collapses to one `await service.run_filter_and_classify_wave()`. `_run_phase2_synth` is untouched in this slice.
- [ ] **Tests**:
  - Unit: semaphore is respected — assert max concurrent holders ≤ configured limit via a counting fake adapter.
  - Integration (happy path): 10 fake news produces the expected 10 classifications **regardless of completion order** (assert by sorted-by-news-id comparison, not by order).
  - Integration (partial failure): one news is rigged to raise `LLMTimeoutError` from the classifier; that coroutine returns `Outcome.fail`, the other 9 succeed, wave 2 (still sequential) runs over those 9.

## Module Map Impact

**Modified**:
- `backend/src/analysis/services.py` — gather wave 1
- `backend/src/analysis/adapters/{qwen,openai}.py` (or equivalent) — semaphore acquisition
- `backend/src/analysis/progress.py` (or wherever progress state lives) — `ProgressCounters`
- `backend/src/dashboard/{dtos,router}.py` — progress DTO shape
- `backend/src/orchestrator/services.py` — single-call phase 2
- `frontend/src/components/PipelineProgress.tsx` (or equivalent) — render counters instead of `current_item` for stage 1
- `backend/src/shared/config*` — two new env vars

**Test boundary**: unit on semaphore limit + integration on 10-news happy path and 1-of-10 LLM-fail path.

## Acceptance

- [ ] Stage 1 runs as a single `asyncio.gather` over all unanalyzed news with no `return_exceptions=True`
- [ ] OpenAI calls acquire `Semaphore(ANALYSIS_OPENAI_CONCURRENCY)`; Qwen calls acquire `Semaphore(ANALYSIS_QWEN_CONCURRENCY)`; both env-configurable; defaults 8 and 4
- [ ] Irrelevant news short-circuits inside the coroutine and does not enter the classifier path
- [ ] `ProgressCounters` exposes `started`, `completed`, `failed`, `in_flight`; per-item `set_current` / `finish_item` for stage 1 is gone
- [ ] Dashboard progress endpoint returns the new counter shape for wave 1; frontend renders it
- [ ] Integration test: 10-news happy path produces expected classifications regardless of completion order
- [ ] Integration test: 1 mocked `LLMTimeoutError` yields `Outcome.fail` for that news, 9 others succeed, sequential stage 2 runs on 9
- [ ] Stage 1 wall-time on a 20-news local smoke run materially below the prior sequential baseline (log the measurement in the PR description)
- [ ] `cd backend && uv run pytest -q` — green
- [ ] `cd backend && uv run mypy --strict src/` — clean
- [ ] `cd backend && uv run ruff check src/ tests/` — clean

## Out of Scope (for this slice)

- Wave 2 parallelization (synth gather + in-flight asset set + deterministic sort) — slice 3
- `CostTracker` and budget enforcement — slice 4
- Per-stage semaphores (separate filter / classifier limits) — explicitly out per PRD
- Semaphore on `CapitalClient` — wave 2 concern, slice 3 if needed
