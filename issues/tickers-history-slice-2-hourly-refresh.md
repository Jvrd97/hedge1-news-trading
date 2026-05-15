# Tickers history slice #2 — hourly self-healing refresh (orchestrator tick → last ~5 days upsert)

**Type**: AFK
**Blocked by**: [#tickers-history-slice-1-backfill-and-chart]
**Estimated**: S-M (2-4h)

Builds on slice #1's `prices/` module. Adds a step to the existing hourly orchestrator tick that fetches the last ~5 daily candles per tracked epic and upserts them — so the current day stays fresh and any gap from `hedge1-scheduler` downtime self-heals. No new cron (per ADR-0010); rides the existing tick. End result: charted history on `TickersPage` stays current automatically without manual backfill re-runs.

## Vertical Slice Layers

- [ ] **Service**: `prices/services.py` — new `refresh_recent()` (or equivalent) that, per epic in `_TRACKED_EPICS`, fetches the last ~5 days via the slice-#1 adapter and upserts all rows through the existing repo upsert. Reuses the slice-#1 adapter, repo, and `UNIQUE(epic, ts)` constraint — no new schema.
- [ ] **Orchestrator**: `backend/src/orchestrator/services.py` — new step in the hourly tick calling `prices.refresh_recent()` via the `prices.api` Protocol. On Capital.com failure: log and continue, do not fail the whole tick (per ADR-0016).
- [ ] **UI**: `frontend/src/pages/TickersPage.tsx` — enable TanStack Query polling so the chart picks up freshly upserted candles (matches the existing 30s-polling pattern used by other pages).
- [ ] **Tests**: integration with testcontainers-postgres + mocked Capital.com — pre-seed history with a gap, run the refresh step, assert the gap is filled and the latest day's row is updated in place (no duplicates); running the step twice in a row produces no duplicate rows.

## Module Map Impact

**New**:
- `backend/tests/integration/test_prices_refresh.py`

**Modified**:
- `backend/src/prices/services.py` — add `refresh_recent()`
- `backend/src/prices/api.py` — add `refresh_recent` to the `PricesService` Protocol
- `backend/src/orchestrator/services.py` — new tick step calling `prices.refresh_recent()`
- `frontend/src/pages/TickersPage.tsx` — enable polling on the prices query

**Test boundary**:
- Integration: wrap around the orchestrator tick step (or `prices.refresh_recent` directly) with testcontainers-postgres + mocked Capital.com HTTP; never call real Capital from pytest

## Acceptance

- [ ] Orchestrator hourly tick has a new step that fetches the last ~5 days per tracked epic and upserts them
- [ ] Running the tick twice in a row produces no duplicate `prices` rows and refreshes the latest day in place
- [ ] Pre-seeded gap in history is filled after one refresh step
- [ ] Capital.com unavailable during the refresh step → logged, tick continues (does not raise)
- [ ] `TickersPage` chart reflects newly upserted candles via polling
- [ ] Coverage on `backend/src/prices/` ≥ 80%
- [ ] `cd backend && uv run pytest` — green; `mypy --strict src/` — clean; `ruff check src/ tests/` — clean
- [ ] `cd frontend && bun tsc --noEmit && bun lint` — clean
- [ ] No new `# type: ignore` without inline justification comment

## Out of Scope (for this slice)

- Initial 2-year backfill — slice #1
- Feeding price history into the LLM analysis prompt — separate later ticket
- A second/independent cron schedule — refresh rides the existing orchestrator tick
- Intraday resolutions — daily only
- Backfilling gaps older than the ~5-day refresh window — re-run the slice-#1 backfill CLI for large gaps
