# AI tab Slice 2 — thread run_id through the chain, Runs mode end-to-end

**Type**: AFK
**Blocked by**: [#ai-stats-tab-slice-1-capture-and-timeline]
**Estimated**: M (2-6h)
**Source**: `issues/PRD-ai-stats-tab.md` (slice 2 of 2)

Builds on slice 1's migration (the `run_id` column already exists, NULL). Threads a single `run_id = uuid4()` generated at `run_hourly_chain` start through `analysis_service_cm` → the `score_and_analyze` Protocol signature → every `record_llm_call` site, so calls group back to the execution that produced them — cron-triggered and manual "Run pipeline" clicks no longer interleave indistinguishably. Adds `GROUP BY run_id` repo aggregation, the `GET /api/llm/runs` + `GET /api/llm/calls?run_id=` endpoints, and the **Runs mode** half of the AI tab: a `Runs / Timeline` toggle, a runs list (time · duration · decision counts · total cost), click-to-expand into the *shared drill-down table from slice 1* filtered to that `run_id`.

After this slice: run the pipeline twice → two distinct `run_id`s → Runs mode lists both executions → click one → drill into exactly that run's calls. The full PRD is delivered.

AFK: no open design decisions; reuses slice 1's `LlmDrillDownTable` component and `/api/llm/calls` endpoint (just adds the `run_id` query param). No new external creds.

## Vertical Slice Layers

- [ ] **Service**: `orchestrator/services.py::run_hourly_chain` — generate `run_id = uuid4()` at run start, pass into `analysis_service_cm`. Both `hedge1-cli hourly-chain` and the HTTP-triggered run produce grouped calls automatically.
- [ ] **Service**: `analysis/api.py` — `score_and_analyze` Protocol signature accepts `run_id: UUID`; `analysis_service_cm` accepts and forwards it. Wired through the existing module API, not a side channel.
- [ ] **Service**: `analysis/services.py` — thread `run_id` into every `record_llm_call` call (the param already exists from slice 1, just stop passing NULL).
- [ ] **Service**: `analysis/repo.py` — `list_calls_by_run(session, run_id) -> list[LLMCallWithNews]` (reuses slice 1's join); `run_summaries(session) -> list[RunSummary]` — `GROUP BY run_id`: `run_id`, `started_at`/`finished_at` from `min/max(created_at)`, per-decision counts, total cost, newest-first. New `RunSummary` frozen dataclass. No `runs` table — derived entirely from `GROUP BY`.
- [ ] **API (module)**: `analysis/api.py` — Protocol + `__all__` expose `list_calls_by_run`, `run_summaries`, `RunSummary`.
- [ ] **API (HTTP)**: `dashboard/router.py` — `GET /api/llm/runs` → per-run summaries newest-first; extend `GET /api/llm/calls` to also accept `run_id=<uuid>` (mutually exclusive with `period`).
- [ ] **API (DTO)**: `dashboard/dtos.py` — Pydantic `RunSummaryDTO`.
- [ ] **UI**: AI tab gets a `Runs / Timeline` toggle. Runs mode: list pipeline runs (time · duration · relevant/irrelevant/signal counts · total cost), newest-first; clicking a run expands the **shared `LlmDrillDownTable` from slice 1** filtered to that `run_id`. Polling faster while a run is active so a run fills in live.
- [ ] **Tests** (TDD: failing test → impl → refactor):
  - Integration: one `run_hourly_chain` writes `llm_calls` all sharing one non-null `run_id`; a second run → distinct `run_id`.
  - Integration: `run_summaries` derives `started_at`/`finished_at` from `min/max(created_at)` and correct per-decision counts via `GROUP BY`.
  - Integration: `list_calls_by_run(run_id)` returns only that run's calls.
  - Integration: `GET /api/llm/runs` newest-first; `GET /api/llm/calls?run_id=<uuid>` returns that run's calls.
  - Frontend: AI tab Runs mode snapshot — toggle, runs list, click-to-expand drill-down filtered to `run_id`.

## Module Map Impact

**New — backend**:
- `backend/tests/integration/test_llm_run_grouping.py`
- `backend/tests/integration/test_llm_runs_endpoint.py`

**Modified — backend**:
- `backend/src/orchestrator/services.py` — `run_id = uuid4()` at run start, forwarded
- `backend/src/analysis/api.py` — `score_and_analyze` signature, `list_calls_by_run`, `run_summaries`, `RunSummary`
- `backend/src/analysis/services.py` — `analysis_service_cm` accepts `run_id`; thread into `record_llm_call`; implement new repo-backed methods
- `backend/src/analysis/repo.py` — `list_calls_by_run`, `run_summaries`, `RunSummary`
- `backend/src/dashboard/router.py` — `/api/llm/runs`, `run_id` param on `/api/llm/calls`
- `backend/src/dashboard/dtos.py` — `RunSummaryDTO`

**Modified — frontend**:
- `frontend/src/pages/AiPage.tsx` — `Runs / Timeline` toggle, Runs mode list
- `frontend/src/api/llm.ts` — `getRuns`, `run_id` param on calls fetch

**Test boundary**:
- Around `orchestrator.run_hourly_chain` (testcontainers + respx GDELT/Ollama/OpenAI) — assert single shared `run_id`.
- Around `analysis.run_summaries` / `list_calls_by_run` (testcontainers Postgres, no HTTP).
- Around `dashboard` `/api/llm/runs` (httpx test client + testcontainers).

## Acceptance

- [ ] One `hedge1-cli hourly-chain` run writes `llm_calls` rows all sharing a single non-null `run_id`; a second run produces a distinct `run_id`.
- [ ] `score_and_analyze` Protocol signature carries `run_id`; `run_id` flows orchestrator → `analysis_service_cm` → `record_llm_call` via the module API, no side channel.
- [ ] `GET /api/llm/runs` returns per-run summaries newest-first (`run_id`, `started_at`/`finished_at` from `min/max(created_at)`, decision counts, total cost) — no `runs` table.
- [ ] `GET /api/llm/calls?run_id=<uuid>` returns that run's calls with news title + url.
- [ ] Browser: AI tab has a working `Runs / Timeline` toggle; Runs mode lists runs newest-first; clicking a run expands the shared drill-down table filtered to that `run_id`; runs (≤50 calls) fit without paging; polling faster during an active run.
- [ ] `dashboard/` still does not touch `llm_calls` directly (ADR-0003).
- [ ] `cd backend && uv run pytest -q` — green; `uv run mypy --strict src/` — clean; `uv run ruff check src/ tests/` — clean.
- [ ] `cd frontend && bun run typecheck` — clean.
- [ ] No new `# type: ignore` without inline justification.

## Out of Scope (для этого slice)

- Everything delivered by slice 1 (migration, capture, Timeline mode, drill-down table component).
- Separate `runs` table with trigger source / persisted duration — never (PRD Out of Scope); revisit only if run-level metadata is later needed.
- Backfilling `run_id` onto pre-slice-2 rows — they stay NULL, invisible in Runs mode (accepted).
- qwen-confidence histogram — phase 2.

## Notes / Risks

- **Merge ordering with slice 4b.** 4b changes `score_and_analyze` to take `quote`; this slice changes the same signature to take `run_id`. Land 4b first, then thread `run_id` through the post-4b signature. If this lands first, 4b rebases.
- A pipeline run producing zero `llm_calls` (all news already analyzed, or GDELT failed) has no `run_id` rows → invisible in Runs mode — accepted limitation.
