# PRD: Tickers History Page — daily candle history for watched instruments

**Status**: Draft
**Date**: 2026-05-15
**Source**: `/grill-me` session, 2026-05-15 (7 branches)
**Related**: `brain-dumps/triaged/2026-05-14-tickers-page-triage.md` (item #1), ADR-0010, ADR-0011, ADR-0019

## Problem Statement

The system trades against instruments (S&P 500, gold, oil) but has no stored price history — only single live quotes via `CapitalClient.get_quote`. There is no daily-candle table, no historical-prices endpoint wrapped on the Capital.com client, and no frontend page to view an instrument's history. `backend/src/prices/prices.py` exists as an empty placeholder; `market/` does not exist. Without persisted history a future slice cannot feed a year of price context to the LLM, and the operator cannot visually inspect what each watched instrument has been doing.

## Solution

Build a new `prices/` module that backfills ~2 years of daily OHLC candles for 3 hardcoded epics from Capital.com REST `/prices/{epic}?resolution=DAY`, stores them in a new `prices` table, refreshes recent days hourly inside the existing orchestrator tick, exposes the history through a Protocol `api.py` and a FastAPI route, and renders it on a new frontend `TickersPage` with a candlestick chart (`lightweight-charts`) and a ticker-switcher. Capital.com REST history access is added to the shared multi-consumer client (`shared/clients/capital_com/`, per ADR-0019). Feeding history into the LLM analysis prompt is explicitly a separate, later ticket.

## User Stories

- As a solo dev, I want ~2 years of daily OHLC candles for S&P 500, gold, and oil stored in a `prices` table so that the system has a persisted price history to chart and (later) reason over.
- As a solo dev, I want the backfill to run as a one-off CLI command so that I populate history once when an instrument is onboarded, and re-running it is safe.
- As a solo dev, I want the backfill to fetch 2 years in a single Capital.com call per epic (the endpoint returns up to 1000 daily bars ≈ 4 years) so that there is no pagination logic.
- As a solo dev, I want the hourly orchestrator tick to fetch the last ~5 days per epic and upsert them so that the current day stays fresh and any gap from scheduler downtime self-heals.
- As a solo dev, I want idempotency enforced by a `UNIQUE(epic, ts)` constraint so that both backfill re-runs and hourly upserts are safe with no application-level locks.
- As a solo dev, I want each OHLC value stored as a single mid price `(bid + ask) / 2` plus a `volume` column so that the table stays compact and chart/LLM consumers get one canonical price per field.
- As a solo dev, I want the Capital.com REST history call wrapped as a new method in `shared/clients/capital_com/` so that `prices/` (and future consumers) get HTTP/auth/retry for free per ADR-0019.
- As a solo dev, I want the `prices/` module to publish a Protocol `api.py` with `get_history(epic)` and `list_tracked_epics()` so that cross-module access stays behind the strict module API.
- As a solo dev, I want a FastAPI route `GET /prices/{epic}/history` in `prices/api.py` returning a DTO (not a domain model) so that the frontend can load candles for a chart.
- As a solo dev, I want a new `TickersPage` with a `lightweight-charts` candlestick chart and tabs to switch between `US500`, `GOLD`, `OIL_CRUDE` so that I can visually inspect each watched instrument without a terminal.

## Acceptance Criteria

- [ ] New Alembic migration (chained off head `cf2b412922ac`) creates table `prices` with columns `id` PK, `epic`, `ts` (date), `open`, `high`, `low`, `close` (numeric, mid price), `volume`, and a `UNIQUE(epic, ts)` constraint; applies and downgrades cleanly
- [ ] `backend/src/prices/prices.py` placeholder is removed; module is `prices/{api,services,models,repo,adapters}.py` per module-first layout
- [ ] `shared/clients/capital_com/` exposes a new method returning parsed daily OHLC history for an epic, converting each `{bid, ask}` pair to mid `(bid + ask) / 2`
- [ ] One-off backfill CLI command populates ~2 years of daily candles for `US500`, `GOLD`, `OIL_CRUDE` in a single Capital.com call per epic; re-running it produces zero duplicate rows (UNIQUE upsert)
- [ ] Orchestrator hourly tick has a new step that fetches the last ~5 days per tracked epic and upserts them; running it twice in a row produces no duplicates and refreshes the latest day
- [ ] `prices.api` Protocol exposes `get_history(epic)` and `list_tracked_epics()`; no other module imports `prices` models/repo directly
- [ ] `GET /prices/{epic}/history` returns a JSON array of candle DTOs for a tracked epic
- [ ] Browser `TickersPage` renders a `lightweight-charts` candlestick chart and tabs switching between `US500`, `GOLD`, `OIL_CRUDE`; the page is wired into `App.tsx` hash routing and `Nav`
- [ ] `cd backend && uv run pytest` — all tests green
- [ ] `cd backend && uv run mypy --strict src/` — clean
- [ ] `cd backend && uv run ruff check src/ tests/` — clean
- [ ] `cd frontend && bun tsc --noEmit && bun lint` — clean
- [ ] No new `# type: ignore` without inline justification comment

## Module Map

- **`backend/src/prices/`** — new module (placeholder `prices.py` deleted).
  - `models.py` — SQLAlchemy 2.0 `Price` model (`Mapped[]` / `mapped_column()`), `UNIQUE(epic, ts)`.
  - `repo.py` — upsert-by-`(epic, ts)`, history query by epic.
  - `adapters.py` — calls the shared Capital.com client's new history method, maps raw bid/ask OHLC → mid candles.
  - `services.py` — backfill (2y, single call/epic) and hourly-refresh (~last 5 days, upsert) logic; `_TRACKED_EPICS = ["US500", "GOLD", "OIL_CRUDE"]` hardcoded constant.
  - `api.py` — Protocol slice (`get_history`, `list_tracked_epics`) **and** the FastAPI route `GET /prices/{epic}/history` returning a DTO.
  - backfill CLI entrypoint (one-off command).
- **`backend/src/shared/clients/capital_com/`** — new method wrapping `GET /api/v1/prices/{epic}?resolution=DAY` + OHLC schema (`shared/clients/`, per ADR-0019).
- **`backend/src/orchestrator/services.py`** — new hourly step calling `prices` refresh.
- **`backend/src/shared/config.py`** — already amended this session: added `capital_com_password`, `capital_com_base_url`, `allow_hedging_mode` (the Capital client could not instantiate without them).
- **`frontend/src/pages/TickersPage.tsx`** — new candlestick page with ticker tabs.
- **`frontend/src/api/prices.ts`** — TanStack Query hook for `GET /prices/{epic}/history`.
- **`frontend/src/App.tsx`** — register route in `Route` union, `getRoute()`, `Nav`, render switch.
- **`frontend/package.json`** — add `lightweight-charts` dependency.

## Implementation Decisions

- **Data source**: Capital.com REST `GET /api/v1/prices/{epic}?resolution=DAY&max=...`. WebSocket is explicitly not used — it streams live quotes and cannot backfill history.
- **Tracked epics** (verified via `/api/v1/markets?searchTerm=` during the grill): `US500` (US 500, INDICES), `GOLD` (Gold, COMMODITIES), `OIL_CRUDE` (Crude Oil Spot / WTI, COMMODITIES). Note `GOLD` differs from the `XAUUSD` epic the orchestrator currently trades — the history page uses `GOLD` deliberately.
- **Backfill**: one-off CLI command, not automatic. `/prices` returns up to 1000 daily bars (≈4 years) in a single response, so 2 years fits in one call per epic — no pagination. Idempotent via `UNIQUE(epic, ts)`.
- **Hourly refresh**: a step inside the existing orchestrator tick (no second cron, per ADR-0010). Fetches the last ~5 days per epic and upserts all of them — covers scheduler-downtime gaps cheaply while keeping the current day fresh.
- **Price storage**: each Capital.com OHLC field arrives as a `{bid, ask}` pair. Store the mid `(bid + ask) / 2` as a single `numeric` per OHLC field. Store `lastTradedVolume` as `volume`. Use `snapshotTimeUTC` for the `ts` date.
- **Schema**: `prices(id, epic, ts date, open, high, low, close numeric, volume, UNIQUE(epic, ts))`. Migration chains off current head `cf2b412922ac`.
- **Cross-module access**: `prices.api` is a Protocol slice; the Capital.com history call lives in the shared client per ADR-0019, not inside `prices/`.
- **API response**: FastAPI route returns a DTO, never the SQLAlchemy domain model.
- **Frontend**: `lightweight-charts` (TradingView) chosen over `recharts` — native candlestick support, ~45kb, no D3. Candlestick chart (full OHLC available). Ticker switching via simple tabs over the chart. Hash-routing pattern continues (no `react-router` migration).

## Testing Decisions

- **Capital.com history adapter**: unit test that bid/ask OHLC pairs map correctly to mid candles; raw payload fixtures hand-crafted (mirroring the existing `capital_com_*` cassette convention), never call real Capital from pytest.
- **Repo upsert idempotency**: integration test (testcontainers-postgres, existing `conftest.py` fixture) — inserting the same `(epic, ts)` twice yields one row with refreshed values, asserting `UNIQUE(epic, ts)` upsert path.
- **Backfill**: integration test with mocked Capital response — asserts row count per epic and that a second run produces no duplicates.
- **Hourly refresh**: integration test — pre-seed history with a gap, run the refresh step, assert the gap is filled and the latest day is updated.
- **API route**: integration test — `GET /prices/{epic}/history` returns candle DTOs for a tracked epic.
- **Frontend**: `bun tsc --noEmit` + `bun lint` clean; manual browser check that `TickersPage` renders candles and tab switching loads each epic.

## Out of Scope

- Feeding a year of price data (365 points, open + close) into the LLM analysis prompt — explicitly a separate, later ticket.
- Storing bid/ask separately (8 price columns) — mid-only for v1.
- A DB-backed registry of watched instruments — epics are a hardcoded constant for now.
- A second/independent cron schedule for price updates — refresh rides the existing orchestrator tick.
- WebSocket live-price streaming on the page.
- Intraday resolutions (hour/minute candles) — daily only.
- Reconciling the `GOLD` vs `XAUUSD` epic discrepancy in the orchestrator's trading path.
- Adding instruments beyond the 3 named (S&P 500, gold, oil).
- A volume histogram sub-chart — `volume` is stored but its visualization is not required for v1.
- `react-router` migration — hash routing continues.

## Open Questions

- **Exact behaviour when Capital.com is unavailable during the hourly refresh step** — log and continue without failing the whole tick (per ADR-0016 logs-only observability) is the assumed default; confirm during implementation.
- **Backfill CLI entrypoint shape** — standalone `python -m src.prices.backfill` vs a subcommand of an existing CLI entrypoint; decide against the current entrypoint conventions during implementation.
