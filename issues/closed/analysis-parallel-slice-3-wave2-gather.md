# Analysis Parallel — Slice 3: Wave 2 gather (synth) + in-flight set + deterministic sort

**Type**: AFK
**Blocked by**: [analysis-parallel-slice-2-wave1-gather]
**Estimated**: M
**PRD**: `issues/PRD-analysis-async-parallelization.md`

## Goal of this slice

Replace the sequential per-asset synth loop with a single `asyncio.gather` started only after wave 1 has fully resolved. Each synth coroutine internally runs Capital.com quote → SQL bars read → GPT-5.5 synth → persist sequentially so the quote stays fresh against its synth. End-to-end visible result: a tick with 3 assets now overlaps the three synth calls; UI shows `Synthesizing: US500, GOLD` while they are in flight.

## Vertical Slice Layers

- [ ] **Service**: `AnalysisServiceImpl.run_synth_wave(asset_names)` becomes `gather(*[self._synthesize_one(asset, in_flight_set) for asset in assets])`. Started **only after** wave 1 has fully resolved (natural barrier — `await` on wave 1 result before issuing wave 2).
- [ ] **Deterministic ordering**: inside `_synthesize_one`, classifications passed to the synth prompt are sorted by `news.published_at ASC` with `news.id ASC` as tiebreak before prompt rendering. Add a unit test that two shuffled inputs produce byte-identical prompts.
- [ ] **Progress reporter**: extend the progress state with a `set[str]` of in-flight asset names. Wave-2 coroutine adds its asset on entry and removes on exit. Dashboard DTO exposes this as `wave2_in_flight: list[str]` (sorted for stable rendering).
- [ ] **CapitalClient concurrent-safety check**: read `backend/src/shared/clients/capital_com/client.py` — if a mutation during auth refresh can race under ≤3 concurrent GETs, add a `Semaphore(1)` around the auth-refresh path (or a single `asyncio.Lock` on the refresh routine). If client is already safe by construction, write a one-line code comment confirming and skip adding a semaphore. Document the finding in the PR description.
- [ ] **Orchestrator**: `_run_phase2_synth` becomes one `await service.run_synth_wave(assets)`. Old sequential loop deleted in the same commit. No feature flag, no `analysis_v2`.
- [ ] **UI**: `PipelineProgress.tsx` (or equivalent) renders the in-flight asset chips for wave 2.
- [ ] **Tests**:
  - Unit: shuffled classifications produce identical synth prompts (proves the sort).
  - Integration (happy path, full pipeline): 10-news happy path through both waves produces expected `synthesis` rows for all assets, regardless of wave-1 completion order.
  - Integration: `wave2_in_flight` contains the asset for the duration of its synth call (asserted via an instrumented fake adapter that pauses inside synth).

## Module Map Impact

**Modified**:
- `backend/src/analysis/services.py` — gather wave 2, in-flight set, sort
- `backend/src/analysis/progress.py` — in-flight `set[str]`
- `backend/src/dashboard/{dtos,router}.py` — `wave2_in_flight` field
- `backend/src/orchestrator/services.py` — single-call phase 2 synth
- `backend/src/shared/clients/capital_com/client.py` — only if auth refresh needs a lock; else untouched
- `frontend/src/components/PipelineProgress.tsx` — render in-flight chips

**Test boundary**: unit on prompt determinism + integration on full-pipeline happy path + integration on in-flight visibility.

## Acceptance

- [ ] Stage 2 runs as a single `asyncio.gather` over assets, started only after stage 1 fully resolved
- [ ] Each synth coroutine runs `quote → bars → synth → persist` sequentially internally
- [ ] Classifications fed to the synth prompt are sorted by `news.published_at ASC`, `news.id ASC`; verified by a unit test on two shuffled inputs
- [ ] Progress state exposes `wave2_in_flight: set[str]`; dashboard DTO exposes a sorted list; UI renders chips
- [ ] CapitalClient concurrent-safety reviewed; if a lock was needed it is added and documented, otherwise the PR notes the verification result
- [ ] Old sequential `_run_phase2_synth` loop is deleted in the same commit (hard cutover per PRD)
- [ ] Integration test: full-pipeline 10-news happy path produces the expected `synthesis` rows independent of wave-1 completion order
- [ ] Integration test: `wave2_in_flight` reports the asset while its synth is paused mid-call
- [ ] `cd backend && uv run pytest -q` — green
- [ ] `cd backend && uv run mypy --strict src/` — clean
- [ ] `cd backend && uv run ruff check src/ tests/` — clean

## Out of Scope (for this slice)

- `CostTracker` budget enforcement — slice 4
- Cross-tick `CostTracker` consistency (advisory-lock already covers single-tick-at-a-time per PRD notes)
- Pre-fetch sub-wave for quotes/bars before synth `gather` — explicitly out per PRD
- A circuit breaker on N consecutive `OperationalError` in wave 1 — explicitly out per PRD
