# Analysis Parallel — Slice 4: CostTracker + LLMBudgetExceededError enforcement

**Type**: AFK
**Blocked by**: [analysis-parallel-slice-3-wave2-gather]
**Estimated**: M
**PRD**: `issues/PRD-analysis-async-parallelization.md`

## Goal of this slice

Finally enforce the ADR-0015 daily budget cap. A `CostTracker` is constructed at tick start with `spent_today` pre-loaded from `SUM(cost_usd) WHERE date=today`, holds the running total under an `asyncio.Lock`, and every OpenAI-paid call performs a pre-flight `check_and_reserve()` inside the OpenAI semaphore. Qwen calls are audited (`cost_usd=0`) but skip the check. When the budget is exhausted, `LLMBudgetExceededError` raises out of the offending coroutine, `gather` cancels the rest, the tick fails partially with already-committed rows intact, and a Telegram alert fires.

End-to-end visible result: hitting the daily cap in production no longer silently overspends — the tick fails loudly and the operator decides whether to raise the cap or investigate burn rate.

## Vertical Slice Layers

- [ ] **Domain**: new `CostTracker` class in `backend/src/analysis/` with:
  - constructor: `from_db(session, budget_usd, today)` → reads `SELECT SUM(cost_usd) FROM llm_calls WHERE date=today`, returns a tracker seeded with `spent_today`
  - `async check_and_reserve(self) -> None` — acquires `asyncio.Lock`, raises `LLMBudgetExceededError` if `spent >= budget`
  - `async record(self, cost_usd: float) -> None` — acquires lock, increments `spent`
- [ ] **Error type**: `LLMBudgetExceededError` exception in `analysis/` (treated as infra-class, not LLM-class — caller does NOT catch it in the error matrix)
- [ ] **Service wiring**: `AnalysisServiceImpl` constructs / receives a `CostTracker` at tick start. Each coroutine receives the tracker via call-site argument (not stored as instance state, to keep service stateless across ticks).
- [ ] **Call sites**:
  - GPT-4o-mini filter fallback: `await tracker.check_and_reserve()` inside the OpenAI semaphore, then HTTP, then `await tracker.record(cost)`
  - GPT-4o-mini classifier: same pattern
  - GPT-5.5 synth: same pattern
  - Qwen filter: **skips** `check_and_reserve`; calls `record_llm_call(..., cost_usd=0)` unchanged
- [ ] **Cancellation behavior**: `LLMBudgetExceededError` propagates out of the coroutine (the slice-1 error matrix does NOT catch it). With wave-level `gather` and no `return_exceptions=True`, that cancels the remaining tasks of the wave. Already-committed rows (classifications / synthesis written before the cancellation) remain in DB by design — the PRD calls this "tick fails partially".
- [ ] **Alerting**: a single `notifier.alert(level="critical", module="analysis", function="cost_tracker", exc=err, context={spent, budget})` fires at the orchestrator layer where the raised `LLMBudgetExceededError` is caught for tick teardown.
- [ ] **Settings**: env `ANALYSIS_DAILY_BUDGET_USD` (default per existing ADR-0015 config) wired into tick start.
- [ ] **Tests**:
  - Unit: `CostTracker.check_and_reserve` raises at `spent >= budget`; `record` is atomic under concurrent calls (assert sum across N coroutines equals N × cost).
  - Unit: Qwen path does not call `check_and_reserve` and writes `cost_usd=0`.
  - Integration (cost-cap exceed): tracker is mocked / preloaded with `spent` very near `budget`; mid-wave a paid call raises `LLMBudgetExceededError`; `gather` cancels remaining tasks; rows committed before the raise remain in DB; alert fires.
  - Integration (idempotency re-run): a tick that has already produced classifications + syntheses is re-run; no duplicate `news_classifications` / `synthesis` rows; `IntegrityError` is resolved via slice-1's fetch-existing path (regression coverage now that all error paths are wired).
- [ ] **Verification (no code change expected)**: re-read `notifier.alert` paths to confirm they do not depend on the per-coroutine session (ADR-0016). Note finding in PR description; file a separate issue if a DB dependency is discovered.
- [ ] **Smoke**: local smoke run on real Qwen + OpenAI with ≥20 unanalyzed news completes successfully, wall-time materially below the prior sequential baseline. One full tick on demo after deploy completes with expected rows and no unexpected alerts.

## Module Map Impact

**New**:
- `backend/src/analysis/cost_tracker.py` (or merged into `services.py` if it stays tiny)
- `backend/src/analysis/exceptions.py` entry for `LLMBudgetExceededError` (if not already present)

**Modified**:
- `backend/src/analysis/services.py` — tracker construction, propagation, no-catch on `LLMBudgetExceededError`
- `backend/src/analysis/adapters/openai.py` (or equivalent) — `check_and_reserve` + `record` around each paid call
- `backend/src/orchestrator/services.py` — top-level catch of `LLMBudgetExceededError` for alerting and tick teardown
- `backend/src/shared/config*` — `ANALYSIS_DAILY_BUDGET_USD`

**Test boundary**: unit on tracker atomicity + integration on cost-cap exceed + integration on idempotent rerun.

## Acceptance

- [ ] `CostTracker` constructed at tick start with `spent_today` pre-loaded from `SUM(cost_usd) WHERE date=today`
- [ ] `CostTracker` holds an `asyncio.Lock` and exposes `check_and_reserve()` and `record(cost)`
- [ ] Every OpenAI-paid call (filter fallback, classifier, synth) calls `check_and_reserve()` before the HTTP request and `record(cost)` after — inside the OpenAI semaphore
- [ ] Qwen calls skip `check_and_reserve()` and write `cost_usd=0` via `record_llm_call`
- [ ] `LLMBudgetExceededError` raises out of the coroutine, `gather` cancels remaining tasks, already-committed rows remain in DB, `notifier.alert` fires
- [ ] `ANALYSIS_DAILY_BUDGET_USD` is env-configurable; default documented
- [ ] Integration test: cost-cap exceed mid-wave behaves as specified
- [ ] Integration test: re-running the same tick produces no duplicate `news_classifications` / `synthesis` rows
- [ ] `notifier.alert` paths verified DB-independent (note in PR; separate issue filed only if a dependency is found)
- [ ] Local smoke run on real Qwen + OpenAI with ≥20 unanalyzed news completes, wall-time materially below prior baseline (log the measurement in PR description)
- [ ] One full tick on demo after deploy completes with expected `llm_calls`, `news_classifications`, `synthesis` rows and no unexpected alerts
- [ ] `cd backend && uv run pytest -q` — green
- [ ] `cd backend && uv run mypy --strict src/` — clean
- [ ] `cd backend && uv run ruff check src/ tests/` — clean

## Out of Scope (for this slice)

- Reservation-based cost cap that predicts `max_expected_cost` per call from `max_tokens` — explicitly out per PRD
- Per-model cost estimate refinement — out per PRD
- A live SSE/websocket event stream for per-item progress — out per PRD
- Per-tick advisory lock changes — out per PRD (existing pattern is sufficient)
- A `failed/total > threshold` follow-up metric for degraded ticks — flagged as recommended follow-up in PRD risks, not in this PRD's scope
