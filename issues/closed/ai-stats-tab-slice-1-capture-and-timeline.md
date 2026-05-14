# AI tab Slice 1 — capture qwen_confidence + raw_response, Timeline view end-to-end

**Type**: AFK
**Blocked by**: none
**Estimated**: L (>6h)
**Source**: `issues/PRD-ai-stats-tab.md` (slice 1 of 2)

Ships the full additive migration `0008` (all three columns, including `run_id` left NULL for now) and the **locally-populatable** half of the capture path: `qwen_confidence` and `raw_response` are written at the existing `record_llm_call` sites inside `analysis/` — no cross-module threading required. Adds happy-path `logger.info` per LLM outcome. Surfaces it end-to-end through a new **"AI" tab in Timeline mode only**: rolling `[24h][7d][30d][All]` filter → summary block → shared drill-down table with expandable rows (formatted view + raw JSON) + "Load more" + polling.

After this slice: run the pipeline → every `llm_call` row has real confidence + raw model output → open the AI tab → see the calls fill in live with a summary. Working system. `run_id` grouping (Runs mode) is slice 2 — the column exists but stays NULL; pre-migration and slice-1 rows are simply invisible in Runs mode later, fully visible here.

AFK: PRD is fully prescriptive, no design decisions open. No new external creds. Existing Qwen/OpenAI cassettes are extended, not re-recorded from scratch.

## Vertical Slice Layers

- [ ] **Schema**: migration `0008_llm_calls_run_and_confidence.py` — ALTER `llm_calls`: ADD `run_id UUID NULL`, `qwen_confidence Numeric(5,4) NULL`, `raw_response JSONB NULL`. All nullable so existing rows stay valid. Reversible downgrade. Migration `0003` untouched. `analysis/models.py` — three new `Mapped[...]` columns.
- [ ] **Service**: `analysis/repo.py::record_llm_call` — accept new params `qwen_confidence: Decimal | None = None`, `raw_response: dict | None = None` (and `run_id: UUID | None = None` plumbed but always NULL this slice). New `LLMCallWithNews` frozen dataclass joining `llm_calls` → `news` (sanctioned cross-module join, title + url).
- [ ] **Service**: `analysis/repo.py` — `list_calls_by_period(session, period, limit=100, offset=0) -> list[LLMCallWithNews]` (rolling window on `created_at`, newest-first); `period_stats(session, period) -> PeriodStats` (decision counts + qwen confidence min/avg/max + borderline count = calls within ±0.05 of `qwen_relevance_threshold`).
- [ ] **Service**: `analysis/services.py` — at every `record_llm_call` site, pass the raw Qwen confidence score (NULL for GPT rows) and the literal model output as `raw_response` (GPT signal JSON / Qwen `{relevant, confidence}`). Emit `logger.info` on **every** outcome incl. happy paths (`relevant`/`irrelevant`/`signal`/`none`) — news title + decision + confidence, no PII (ADR-0016).
- [ ] **API (module)**: `analysis/api.py` — Protocol + `__all__` expose `list_calls_by_period`, `period_stats`, and the `LLMCallWithNews` / `PeriodStats` types. `dashboard/` never touches `llm_calls` directly (ADR-0003).
- [ ] **API (HTTP)**: `dashboard/router.py` — `GET /api/llm/calls?period=24h|7d|30d|all&limit=100&offset=0` → `LLMCallWithNews` rows newest-first; `GET /api/llm/stats?period=...` → period stats. Invalid `period` → 400; `period=all` → unbounded.
- [ ] **API (DTO)**: `dashboard/dtos.py` — Pydantic `LLMCallWithNewsDTO` (news title + url, model, decision, confidence, qwen_confidence, tokens, cost, raw_response) and `PeriodStatsDTO`. Domain rows never returned raw.
- [ ] **UI**: new "AI" nav tab. Timeline mode only: rolling `[24h][7d][30d][All]` filter driving both the summary block (decision counts + qwen confidence min/avg/max + borderline counter) and the shared drill-down table. Table row = clickable news title (`<a target="_blank">`, reuse NewsTable pattern), model, decision, confidence, tokens, cost. Row expandable (`expandedRowId` discriminated-union state) → formatted field view (GPT: asset/direction/confidence/TP/SL/reasoning; Qwen: relevant/confidence) stacked above raw JSON `<pre>`. Server-side `limit` + "Load more" button. Auto-refresh by polling, faster while a run is active.
- [ ] **Tests** (TDD: failing test → impl → refactor):
  - Integration: `record_llm_call` persists `qwen_confidence` + `raw_response`; round-trips via `list_calls_by_period`.
  - Integration: `analysis/services.py` writes non-null `qwen_confidence` on Qwen rows, NULL on GPT rows; non-null `raw_response` on all rows (respx OpenAI + Ollama).
  - Integration: `period_stats` borderline count = calls within ±0.05 of threshold; min/avg/max correct.
  - Integration: `GET /api/llm/calls` pagination — `offset` advances window; `GET /api/llm/stats` shape; invalid `period` → 400.
  - Frontend: AI tab Timeline snapshot — summary block, drill-down table, expanded row formatted view + raw JSON.

## Module Map Impact

**New — backend**:
- `backend/alembic/versions/0008_llm_calls_run_and_confidence.py`
- `backend/tests/integration/test_llm_calls_capture.py`
- `backend/tests/integration/test_llm_period_repo.py`
- `backend/tests/integration/test_llm_endpoints.py`

**Modified — backend**:
- `backend/src/analysis/models.py` — three new `Mapped` columns
- `backend/src/analysis/repo.py` — `record_llm_call` params, `LLMCallWithNews`, `list_calls_by_period`, `period_stats`, `PeriodStats`
- `backend/src/analysis/services.py` — populate new fields at `record_llm_call` sites, happy-path `logger.info`
- `backend/src/analysis/api.py` — Protocol + `__all__` extension
- `backend/src/dashboard/router.py` — `/api/llm/calls`, `/api/llm/stats`
- `backend/src/dashboard/dtos.py` — `LLMCallWithNewsDTO`, `PeriodStatsDTO`

**New — frontend**:
- `frontend/src/pages/AiPage.tsx`, `frontend/src/api/llm.ts`
- shared `LlmDrillDownTable` component (consumed again by slice 2 Runs mode)

**Modified — frontend**:
- nav / router — register "AI" tab

**Test boundary**:
- Around `analysis.record_llm_call` + `list_calls_by_period` + `period_stats` (testcontainers Postgres, no HTTP).
- Around `analysis/services.py` capture path (testcontainers + respx Ollama/OpenAI).
- Around `dashboard` endpoints (httpx test client + testcontainers).

## Acceptance

- [ ] `alembic upgrade head` / `alembic downgrade -1` clean on `0008`; `run_id UUID NULL`, `qwen_confidence Numeric(5,4) NULL`, `raw_response JSONB NULL` added; migration `0003` untouched.
- [ ] Pre-migration `llm_calls` rows valid post-upgrade (all three new columns NULL); visible in Timeline mode without confidence/raw.
- [ ] One `hedge1-cli hourly-chain` run: Qwen rows have non-null `qwen_confidence` matching the adapter's raw score; GPT rows have `qwen_confidence` NULL; every row has non-null `raw_response` with the literal model output.
- [ ] `analysis/services.py` emits a `logger.info` for each LLM outcome incl. happy paths — visible in the Logs tab during a run.
- [ ] `dashboard/` does not import/query `llm_calls` / `analysis.models` / `analysis.repo` directly (grep clean) — all via `analysis/api.py` (ADR-0003).
- [ ] `GET /api/llm/calls?period=7d&limit=100&offset=0` → calls newest-first with news title + url; `offset` advances for "Load more". `GET /api/llm/stats?period=7d` → decision counts + qwen confidence min/avg/max + borderline count. Invalid `period` → 400; `period=all` → unbounded.
- [ ] Browser shows an "AI" nav tab; Timeline `[24h][7d][30d][All]` filter drives summary block + drill-down table; rows expand to formatted field view + raw JSON `<pre>`; news title is a clickable new-tab link; "Load more" appends the next page; tab auto-refreshes via polling.
- [ ] `cd backend && uv run pytest -q` — green; `uv run mypy --strict src/` — clean; `uv run ruff check src/ tests/` — clean.
- [ ] `cd frontend && bun run typecheck` — clean.
- [ ] No new `# type: ignore` without inline justification; no magic numbers (borderline ±0.05, default limit 100 — named constants).

## Out of Scope (для этого slice)

- `run_id` population / threading through orchestrator — slice 2. Column exists but stays NULL.
- Runs mode UI, `Runs / Timeline` toggle, `GET /api/llm/runs`, `GET /api/llm/calls?run_id=`, per-run `GROUP BY run_id` summaries — slice 2.
- Separate `runs` table — never (PRD Out of Scope).
- Valkey / Redis caching — never (PRD Out of Scope).
- qwen-confidence histogram — phase 2.
- GPT-prompt asset-mismatch fix — tracked separately.

## Notes / Risks

- **Merge ordering with slice 4b.** Issue 4b (quote-driven LLM) modifies `analysis/services.py`, `analysis/api.py`. No design conflict, but a real merge-conflict risk. Recommended: land 4b first, then this slice rebases onto the post-4b `score_and_analyze` signature. If this lands first, 4b rebases.
- A pipeline run producing zero `llm_calls` writes no rows — accepted limitation (matters more for slice 2's Runs mode).
