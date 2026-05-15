# Tickers history slice #1 — backfill + candlestick chart (Capital REST → `prices` table → /prices/{epic}/history → TickersPage)

**Type**: AFK
**Blocked by**: none
**Estimated**: M-L (4-8h)

Thin vertical through a new `prices/` module. A one-off CLI command backfills ~2 years of daily OHLC candles for 3 hardcoded epics from Capital.com REST, stores them in a new `prices` table, and a new frontend `TickersPage` renders them as a candlestick chart with a ticker-switcher. Proves end-to-end: CLI trigger → shared Capital.com client → cross-module Protocol API → repo upsert → FastAPI DTO → React chart. End result is fully usable: run the backfill once, browse 2 years of history for S&P 500, gold, and oil.

## Vertical Slice Layers

- [ ] **Schema**: new Alembic migration (chained off head `cf2b412922ac`) creates table `prices` — `id` PK, `epic`, `ts` (date), `open`, `high`, `low`, `close` (numeric, mid price), `volume`, `UNIQUE(epic, ts)`. Reversible.
- [ ] **Shared client**: new method in `shared/clients/capital_com/` wrapping `GET /api/v1/prices/{epic}?resolution=DAY&max=...` + an OHLC schema; converts each `{bid, ask}` pair to mid `(bid + ask) / 2`, uses `snapshotTimeUTC` for the date, maps `lastTradedVolume` to volume.
- [ ] **Service**: `prices/` module — `models.py` (`Price` SQLAlchemy 2.0 model), `repo.py` (upsert-by-`(epic, ts)`, history query by epic), `adapters.py` (calls shared client, maps raw → mid candles), `services.py` (backfill: one call per epic, `_TRACKED_EPICS = ["US500", "GOLD", "OIL_CRUDE"]` constant). Delete placeholder `backend/src/prices/prices.py`.
- [ ] **API**: `prices/api.py` — Protocol slice (`get_history(epic)`, `list_tracked_epics()`) **and** FastAPI route `GET /prices/{epic}/history` returning a candle DTO array (Pydantic, never the domain model).
- [ ] **API**: backfill CLI command (one-off) — backfills all 3 tracked epics; idempotent via `UNIQUE(epic, ts)`.
- [ ] **UI**: `frontend/src/pages/TickersPage.tsx` — `lightweight-charts` candlestick chart + tabs switching between `US500`, `GOLD`, `OIL_CRUDE`; `frontend/src/api/prices.ts` TanStack Query hook; wired into `App.tsx` (`Route` union, `getRoute()`, `Nav`, render switch); add `lightweight-charts` to `frontend/package.json`.
- [ ] **Tests**: unit (bid/ask OHLC → mid candle mapping, from hand-crafted raw fixtures); integration with testcontainers-postgres (backfill with mocked Capital response → row count per epic, second run → 0 duplicates; repo upsert: same `(epic, ts)` twice → one row, refreshed values; `GET /prices/{epic}/history` → correct DTO array).

## Module Map Impact

**New**:
- `backend/alembic/versions/<rev>_prices.py` — `prices` table, chained off `cf2b412922ac`
- `backend/src/prices/__init__.py`
- `backend/src/prices/api.py` — `class PricesService(Protocol)` + FastAPI route `GET /prices/{epic}/history`
- `backend/src/prices/models.py` — `class Price(Base)` with `Mapped[]`/`mapped_column()`, `UNIQUE(epic, ts)`
- `backend/src/prices/repo.py` — upsert-by-`(epic, ts)`, history query
- `backend/src/prices/adapters.py` — shared-client call + raw bid/ask → mid candle mapping
- `backend/src/prices/services.py` — backfill logic, `_TRACKED_EPICS` constant
- backfill CLI command file (per current CLI entrypoint conventions)
- `backend/tests/unit/test_prices_candle_mapping.py`
- `backend/tests/integration/test_prices_backfill.py`
- `backend/tests/.cassettes/` (or existing convention) — hand-crafted Capital.com `/prices` raw fixture
- `frontend/src/api/prices.ts` — typed query hook
- `frontend/src/pages/TickersPage.tsx`

**Modified**:
- `backend/src/shared/clients/capital_com/client.py` — new history method + `_PRICES_PATH`
- `backend/src/shared/clients/capital_com/schemas.py` — OHLC history schema
- `backend/src/shared/config.py` — already amended this session (`capital_com_password`, `capital_com_base_url`, `allow_hedging_mode`)
- `backend/src/web/main.py` (or wherever routers are included) — include `prices` router
- CLI entrypoint registration file — register the backfill subcommand
- `frontend/src/App.tsx` — routing for the tickers page
- `frontend/package.json` — add `lightweight-charts`

**Deleted**:
- `backend/src/prices/prices.py` (empty placeholder)

**Test boundary**:
- Unit: candle-mapping is a pure function from raw JSON — no HTTP, no DB
- Integration: wrap around `prices.services` backfill with testcontainers-postgres + mocked Capital.com HTTP (`respx`), never call real Capital from pytest

## Acceptance

- [ ] Migration applies and downgrades cleanly; `prices` table has `UNIQUE(epic, ts)`
- [ ] `backend/src/prices/prices.py` placeholder is removed; module follows `{api,services,models,repo,adapters}.py` layout
- [ ] Backfill CLI command populates ~2 years of daily candles for `US500`, `GOLD`, `OIL_CRUDE` (one Capital.com call per epic, no pagination)
- [ ] Re-running the backfill produces 0 duplicate rows
- [ ] `curl http://localhost:8000/prices/US500/history` returns a JSON array of candle DTOs
- [ ] `prices.api` Protocol exposes `get_history` and `list_tracked_epics`; no other module imports `prices` models/repo directly
- [ ] Browser `TickersPage` renders a candlestick chart and tab switching loads `US500`, `GOLD`, `OIL_CRUDE`
- [ ] Capital.com raw fixture committed; integration tests green offline
- [ ] Coverage on `backend/src/prices/` ≥ 80%
- [ ] `cd backend && uv run pytest` — green; `mypy --strict src/` — clean; `ruff check src/ tests/` — clean
- [ ] `cd frontend && bun tsc --noEmit && bun lint` — clean
- [ ] No new `# type: ignore` without inline justification comment

## Out of Scope (for this slice)

- Hourly self-healing refresh step in the orchestrator tick — slice #2
- Feeding price history into the LLM analysis prompt — separate later ticket
- Storing bid/ask separately — mid-only
- DB-backed watched-instruments registry — hardcoded constant
- Intraday resolutions — daily only
- Volume histogram sub-chart — `volume` stored, not visualized
- Auto-refresh / polling on the page — static load is fine for this slice (refresh capability lands in slice #2)
- Reconciling `GOLD` vs `XAUUSD` in the orchestrator trading path
