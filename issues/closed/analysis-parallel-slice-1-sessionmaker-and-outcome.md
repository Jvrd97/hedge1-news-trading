# Analysis Parallel — Slice 1: Sessionmaker injection + Outcome dataclass + error matrix

**Type**: AFK
**Blocked by**: none
**Estimated**: L
**PRD**: `issues/PRD-analysis-async-parallelization.md`

## Goal of this slice

Reshape `AnalysisServiceImpl` so each unit of analysis work owns its own `AsyncSession`, returns an `Outcome` value in band, and handles DB/LLM errors via the explicit error matrix from the PRD — all while **preserving current sequential behavior** end-to-end. No `asyncio.gather`, no semaphores, no CostTracker yet. This is the shape change that unblocks everything else.

After this slice the pipeline still runs sequentially, still passes every existing test, and a tick still produces the same `news_classifications` / `synthesis` rows — but the plumbing is concurrency-ready.

## Vertical Slice Layers

- [ ] **Service**: `AnalysisServiceImpl.__init__` takes `async_sessionmaker[AsyncSession]` instead of `AsyncSession`; no instance-level session state. Internal `_filter_and_classify_one(news_id)` and `_synthesize_one(asset)` open `async with sessionmaker() as session` for the duration of one coroutine.
- [ ] **Module API**: `analysis.api.analysis_service_cm` signature changed to accept `async_sessionmaker` (hard cutover, old `AsyncSession` parameter removed). `AnalysisService` Protocol updated accordingly.
- [ ] **Repo**: every analysis repo function (`record_llm_call`, `insert_classification`, `persist_synthesis`, `has_classification`, `get_by_news_id`) becomes stateless — accepts `AsyncSession` as a parameter, never holds one.
- [ ] **Domain types**: new `Outcome` dataclass `(classification: Classification | None, filter: FilterOutcome, error: str | None)` with `Outcome.ok(...)` / `Outcome.fail(reason)` constructors. Delete the `last_filter_outcome` module-level singleton; filter outcome is returned in band.
- [ ] **Error handling matrix** inside each coroutine:
  - `IntegrityError` → `rollback` + repo fetch-existing + `Outcome.ok(existing)` (idempotency race)
  - `OperationalError` → `rollback` + log warning + one retry in a fresh session; second failure raises
  - other `SQLAlchemyError` → `rollback` + raise (fail the tick)
  - `LLMTimeoutError` / `LLMValidationError` / `httpx.HTTPStatusError` → `notifier.alert` + `Outcome.fail(reason)` (no raise)
  - bare `except Exception` is forbidden
- [ ] **Orchestrator**: `_run_phase2` / `_run_phase2_synth` updated to pass the sessionmaker into `analysis_service_cm` and to iterate over results-by-`Outcome` instead of mutating a singleton. Still a `for ... in ...` loop — parallelization comes in slice 2.
- [ ] **Tests**: existing analysis unit + integration tests adapted to the new signatures. New unit test for each error branch (IntegrityError-as-idempotency, OperationalError-retry-once, LLMTimeoutError → Outcome.fail).

## Module Map Impact

**Modified**:
- `backend/src/analysis/services.py` — `AnalysisServiceImpl` reshape
- `backend/src/analysis/api.py` — Protocol + `analysis_service_cm` signature
- `backend/src/analysis/repo.py` — stateless repo functions
- `backend/src/analysis/dtos.py` (or domain module) — `Outcome` dataclass
- `backend/src/orchestrator/services.py` — pass sessionmaker through; consume `Outcome`
- `backend/tests/unit/test_analysis_*.py` and `backend/tests/integration/test_analysis_*.py`

**Deleted**:
- `last_filter_outcome` module-level singleton (wherever it lives in `analysis/`)

**Test boundary**: unit tests on each error branch via mocked adapters + an in-memory or test DB; integration test re-uses the existing analysis tick fixture.

## Acceptance

- [ ] `AnalysisServiceImpl.__init__` accepts `async_sessionmaker[AsyncSession]` and holds no session as instance state
- [ ] `analysis_service_cm` signature is sessionmaker-based; old `AsyncSession` parameter is gone (hard cutover, no compatibility shim)
- [ ] `last_filter_outcome` singleton removed from the codebase
- [ ] Each repo function used in analysis takes an `AsyncSession` parameter and is stateless
- [ ] `Outcome` dataclass exists with `ok` / `fail` constructors and is the return value of `_filter_and_classify_one` and `_synthesize_one`
- [ ] Error matrix branches each have a unit test that asserts the documented behavior (rollback, retry, alert, Outcome shape)
- [ ] `bare except Exception` does not appear in any new analysis code path
- [ ] Behavior unchanged end-to-end: a tick with the existing fixtures produces the same `news_classifications` / `synthesis` rows as before
- [ ] `cd backend && uv run pytest -q` — green
- [ ] `cd backend && uv run mypy --strict src/` — clean
- [ ] `cd backend && uv run ruff check src/ tests/` — clean

## Out of Scope (for this slice)

- `asyncio.gather`, semaphores, parallel waves — slice 2 / slice 3
- `ProgressCounters` dataclass and in-flight set — slice 2 / slice 3
- `CostTracker` and `LLMBudgetExceededError` — slice 4
- Deterministic sort of classifications for synth prompt — slice 3 (where the synth prompt actually changes)
- Smoke run against real Qwen + OpenAI — final slice 4 acceptance
