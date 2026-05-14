# PRD: Issue 4 — Execution + Portfolio Vertical (Capital.com demo)

**Status**: Draft
**Date**: 2026-05-14
**Source**: `/grill-me` session, 2026-05-14 (16 branches)
**Related**: `issues/slice-1-issue-4-execution-vertical.md`, ADR-0005, ADR-0011, ADR-0012 (refined 2026-05-14), ADR-0014, ADR-0016 (amended 2026-05-14), ADR-0018, ADR-0019, ADR-0020

## Problem Statement

Issues 1-3 закрыты: foundation, news vertical, analysis vertical работают end-to-end до момента, когда LLM возвращает `TradeSignal`. Сигнал просто оседает в `signals` таблице — ничего не исполняется на брокере. Без этого slice'а tracer-bullet останавливается перед самой рискованной частью пути и не доказывает, что Protocol-API контракты, FSM idempotency и shared multi-consumer client'а выдерживают real external side-effect.

## Solution

Достроить Phase 3 hourly chain'а: для каждого `Signal` с `direction != NONE` вызывать `risk → execution → Capital.com /positions` (market order с absolute TP/SL), записывать FSM-managed `trades` row, синхронизировать `account_snapshots` с broker'а, и рендерить два новых dashboard-page (`/trades`, `/account`). Capital.com REST живёт в `shared/clients/capital_com/` (per ADR-0019), idempotency держится только на DB UNIQUE constraints (Capital не поддерживает client-side keys), notifier deferred to slice #5, scheduler — issue 5.

## User Stories

- As a solo dev, I want LLM to output absolute TP/SL prices (not pcts) so that downstream sizing/order placement is deterministic without LLM doing arithmetic on percentages.
- As a solo dev, I want orchestrator to fetch a fresh Capital.com quote *before* the analysis call so that LLM has price context to reason about absolute TP/SL.
- As a solo dev, I want `analysis.score_and_analyze(news, quote)` to remain pure of broker imports so that ADR-0003 strict module API holds.
- As a solo dev, I want Capital.com client to live in `src/shared/clients/capital_com/` so that `execution/`, `portfolio/`, and future `market/` can each publish their own Protocol slice without duplicating HTTP/auth/retry code.
- As a solo dev, I want CapitalClient to be `async with`-scoped per orchestrator tick so that the CST + X-SECURITY-TOKEN session is reused for all calls within a tick (TLS reuse, no relogin per call).
- As a solo dev, I want CapitalClient to call `GET /accounts/preferences` at session-init and refuse to start if `hedgingMode != OFF` (with `ALLOW_HEDGING_MODE=true` escape hatch) so that the partial UNIQUE index assumption (max one active trade per asset) is not silently violated.
- As a solo dev, I want CapitalClient to cache `/markets/{epic}` `dealingRules` (min_distance, min_deal_size, deal_size_step, leverage) per-instance lazy-on-first-use so that we don't refetch per signal.
- As a solo dev, I want `risk.evaluate_and_persist(signal)` to internally collect equity (from portfolio), quote + dealing_rules (from CapitalClient), and active-trade flag (from execution), then run pure helpers for sizing and TP/SL validation, so that orchestrator stays a thin wiring layer.
- As a solo dev, I want pure top-level helpers `_compute_size`, `_tp_sl_on_correct_side`, `_meets_min_distance` extracted from `RiskServiceImpl` so that they are unit-testable without mocking three services.
- As a solo dev, I want every order to use Capital.com `POST /positions` (market order with `stopLevel` + `limitLevel` absolute prices) so that issue 4 ships the simplest viable execution path; limit-orders + WS hybrid are explicitly slice #2+ work.
- As a solo dev, I want `execution/executor.py::execute(intent)` to follow FSM `PENDING → SENT → CONFIRMED|FAILED` per ADR-0012 (refined) so that crash recovery is deterministic from DB state alone.
- As a solo dev, I want `execute()` to follow each external HTTP call with its own short transaction (per ADR-0011) so that no DB transaction wraps an HTTP call.
- As a solo dev, I want `/confirms/{dealReference}` polled with 3× 200ms bounded retry after `POST /positions` so that 99% of market fills resolve to terminal CONFIRMED|FAILED within 600ms; SENT-stuck rows wait for slice #2 WS reconcile.
- As a solo dev, I want a `PENDING` trade row found on retry (crash recovery) to be marked FAILED with `failure_reason="abandoned PENDING from prior tick"` so that we never risk a duplicate broker position; false-FAILED rate is acceptable on demo and reconcile lands in slice #2.
- As a solo dev, I want order idempotency enforced through three layered UNIQUE constraints (`trade_intents.signal_id`, `trades.intent_id`, `trades(asset) WHERE active partial`) so that no application-level locks are needed and concurrency is database-enforced.
- As a solo dev, I want `account_snapshots` to be append-only (INSERT per `sync_from_broker()`) so that historical equity is queryable for future analytics without separate event log.
- As a solo dev, I want orchestrator Phase 3 to call `portfolio.sync_from_broker()` exactly once before the per-signal loop so that `risk.evaluate_and_persist` can read latest snapshot via `portfolio.snapshot_account()` without fallback or hidden side-effects.
- As a solo dev, I want orchestrator Phase 3 to skip silently with `phase3_skipped_no_capital_creds` log when `CAPITAL_COM_API_KEY` is empty so that analysis-only standalone runs (news + signals) are still possible without broker config.
- As a solo dev, I want `signals.processed_at` to be set after every `risk.evaluate_and_persist` call (regardless of intent created or skipped) so that the next tick filters via `WHERE processed_at IS NULL` and never re-evaluates the same signal twice.
- As a solo dev, I want browser at `/trades` to show a Card with sortable Table (created_at, asset, direction Badge, size, entry est., TP/SL, status Badge, deal_id truncated, failure_reason) auto-refreshing every 30s, and `/account` to show a 4-metric grid (Balance, Available, P&L, Equity) so that I can watch the system without a terminal.
- As a solo dev, I want all critical errors logged via `logger.exception(... extra={"event_class": "critical_alert", ...})` so that slice #5 can grep and wire the `notifier/` module with zero code-site changes.
- As a solo dev, I want `CAPITAL_COM_MODE=live` to fail boot via Pydantic `model_validator` unless `LIVE_TRADING_CONFIRMED=true` so that ADR-0018 dual-flag is enforced before any HTTP call happens.

## Acceptance Criteria

- [ ] All 5 migrations apply and downgrade cleanly: `0005_trade_intents`, `0006_trades` (no `client_request_id` column), `0007_account_snapshots`, `0008_trades_active_per_asset_partial_unique`, `0009_signals_absolute_prices_and_processed_at` (adds `take_profit_price`, `stop_loss_price`, `entry_price_estimate`, `quote_fetched_at`, `processed_at`)
- [ ] Partial UNIQUE index `trades_active_per_asset` exists with predicate `WHERE status IN ('PENDING','SENT','CONFIRMED') AND closed_at IS NULL`; second concurrent INSERT for same asset fails with `IntegrityError` matching `trades_active_per_asset`
- [ ] Test `test_partial_unique_allows_after_failed` passes (FAILED trade does not block subsequent active intent on same asset)
- [ ] `docker compose run --rm hedge1-cli hourly-chain` (with valid `.env`) executes Phase 1 (news) → Phase 2 (analysis with current Capital.com quote in prompt) → Phase 3 (portfolio.sync → risk.evaluate → execution.execute) without uncaught exceptions
- [ ] After first tick yielding `direction != NONE`: `trade_intents` row created, `trades` row transitioned PENDING → SENT → CONFIRMED, `broker_deal_reference` and `broker_order_id` both non-null, `signals.processed_at` is set, `account_snapshots` has 1 fresh row
- [ ] Real position visible in Capital.com demo UI with TP and SL set to the absolute price levels from `signals.take_profit_price` / `signals.stop_loss_price` (manual visual check)
- [ ] Re-running `hourly-chain` immediately for same signal: zero second `trade` (defensive PENDING-found path or `signals.processed_at` filter blocks); risk-stub blocks new intent for asset with existing active trade
- [ ] SELL replay: signal with `direction=SELL` → trade opens as short, `take_profit_price < entry_price_estimate`, `stop_loss_price > entry_price_estimate`
- [ ] Boot fails with explicit error if `CAPITAL_COM_MODE=live` and `LIVE_TRADING_CONFIRMED=false`
- [ ] CapitalClient session-init fails with `IncompatibleAccountConfig` if `/accounts/preferences` returns `hedgingMode != OFF` (and `ALLOW_HEDGING_MODE != true`)
- [ ] `curl http://localhost:8000/api/trades?limit=50` returns JSON array of TradeDTO; `curl http://localhost:8000/api/account` returns latest AccountSnapshotDTO
- [ ] Browser `/trades` shows table with 4-color status Badge (yellow/blue/green/red); `/account` shows 4-metric grid; both auto-refresh every 30s
- [ ] `cd backend && uv run pytest --cov=src --cov-report=term-missing` — all tests green; per-module coverage ≥80% for `execution/`, `portfolio/`, `risk/`, `shared/clients/capital_com/` (eyeballed in PR review; no automated gate in this issue)
- [ ] `cd backend && uv run mypy --strict src/` — clean
- [ ] `cd backend && uv run ruff check src/ tests/` — clean
- [ ] `cd frontend && bun tsc --noEmit && bun lint` — clean
- [ ] No new `# type: ignore` without inline justification comment

## Module Map

**New modules — backend:**

- `backend/src/shared/clients/__init__.py` — package marker (per ADR-0019)
- `backend/src/shared/clients/capital_com/__init__.py`
- `backend/src/shared/clients/capital_com/client.py` — `CapitalClient` async context manager (login + session token cache + CST/X-SECURITY-TOKEN refresh on 401), methods: `get_account_preferences()`, `get_account()`, `get_quote(epic)`, `get_market_details(epic)` cached, `place_order(epic, direction, size, stopLevel, limitLevel)`, `get_confirms(dealReference)`. Boot-time validation refuses `hedgingMode != OFF` unless `ALLOW_HEDGING_MODE=true`.
- `backend/src/shared/clients/capital_com/auth.py` — session login flow + token state
- `backend/src/shared/clients/capital_com/errors.py` — domain exceptions: `CapitalAuthError`, `CapitalRejectedError`, `CapitalTransportError`, `IncompatibleAccountConfig`
- `backend/src/shared/clients/capital_com/schemas.py` — Pydantic response models (parsed from raw Capital JSON, internal use)
- `backend/src/portfolio/__init__.py`, `api.py`, `models.py`, `repo.py`, `services.py` — `PortfolioService` Protocol with `snapshot_account() -> AccountSnapshotDTO` (raises `NoSnapshotError` if empty) and `sync_from_broker() -> AccountSnapshotDTO` (fetches `/accounts`, INSERTs append-only row, returns DTO)
- `backend/src/execution/__init__.py`, `api.py`, `executor.py` (NOT `services.py`), `models.py`, `repo.py`, `asset_mapping.py`, `enums.py`
  - `executor.py` = `ExecutionServiceImpl` with `execute(intent) -> Trade`, `has_active_trade_for_asset(asset) -> bool`, `list_open_trades() -> list[Trade]`
  - `enums.py` = `AssetCode` StrEnum (SPY, QQQ, IWM, DIA, GLD, TLT — 6 entries), `TradeStatus` StrEnum (PENDING, SENT, CONFIRMED, FAILED), `Direction` re-import or duplicate
  - `asset_mapping.py` = `ASSET_TO_CAPITAL: dict[AssetCode, CapitalEpic]` with only SPY populated (`epic="US500"`, `price_decimals=1` — actual epic confirmed by user during human-in-the-loop step), `resolve_epic()` raises `UnsupportedAssetError` for unmapped
- `backend/src/risk/__init__.py`, `api.py`, `services.py` — `RiskServiceImpl` (stateful per Q9-B): constructor injects `session`, `portfolio: PortfolioService`, `execution: ExecutionService`, `capital_client: CapitalClient`, `max_position_pct: Decimal`. Single method `evaluate_and_persist(signal) -> TradeIntent | None`. Pure helpers `_compute_size`, `_tp_sl_on_correct_side`, `_meets_min_distance` as top-level functions.
- `backend/alembic/versions/0005_trade_intents.py` — `trade_intents` table: `id` UUIDv4 PK, `signal_id` FK UNIQUE, `asset`, `direction`, `size`, `take_profit_price`, `stop_loss_price`, `entry_price_estimate`, `created_at`
- `backend/alembic/versions/0006_trades.py` — `trades` table: `id` BIGSERIAL PK, `intent_id` UUID FK UNIQUE, `asset`, `direction`, `size`, `entry_price_estimate`, `take_profit_price`, `stop_loss_price`, `status` String(16), `broker_deal_reference` nullable, `broker_order_id` nullable, `failure_reason` nullable, `closed_at` nullable, `closed_price` nullable, `created_at`. NO `client_request_id` column (per Q4 / ADR-0012 refined).
- `backend/alembic/versions/0007_account_snapshots.py` — `account_snapshots` table: `id` BIGSERIAL PK, `account_id` String(64) indexed, `currency` String(3), `balance` Numeric(18,4), `available` Numeric(18,4), `profit_loss` Numeric(18,4), `synced_at` TIMESTAMPTZ default now() with descending index. Append-only.
- `backend/alembic/versions/0008_trades_active_per_asset_partial_unique.py` — partial UNIQUE: `CREATE UNIQUE INDEX trades_active_per_asset ON trades (asset) WHERE status IN ('PENDING','SENT','CONFIRMED') AND closed_at IS NULL`
- `backend/alembic/versions/0009_signals_absolute_prices_and_processed_at.py` — ALTER signals: ADD `take_profit_price`, `stop_loss_price`, `entry_price_estimate`, `quote_fetched_at`, `processed_at`; CREATE INDEX `idx_signals_unprocessed ON signals(created_at) WHERE processed_at IS NULL`
- `backend/tests/unit/test_fsm.py` — FSM transitions matrix, pure
- `backend/tests/unit/test_position_size.py` — `_compute_size` against various equity/leverage/quote inputs + min_deal_size clamp + deal_size_step rounding
- `backend/tests/unit/test_tp_sl_direction.py` — BUY: TP > entry, SL < entry; SELL: flipped; both reject nonsensical inputs
- `backend/tests/unit/test_min_distance_validation.py` — `_meets_min_distance` accepts/rejects per dealing_rules.min_distance
- `backend/tests/integration/test_execution_idempotency.py` — `execute()` called twice for same intent → exactly one `respx`-recorded `POST /positions` call, both calls return same Trade row
- `backend/tests/integration/test_partial_unique_active.py` — second active trade per asset raises IntegrityError; FAILED row does not block
- `backend/tests/integration/test_orchestrator_full_chain.py` — Phase 1 + 2 + 3 with respx mocks for GDELT, Ollama (Qwen filter), OpenAI (with quote in prompt — re-recorded cassette), Capital.com (login + preferences + market + positions + confirms)
- `backend/tests/integration/test_portfolio_sync.py` — `sync_from_broker()` inserts new row each call; `snapshot_account()` returns latest by synced_at DESC
- `backend/tests/integration/test_risk_evaluate.py` — `RiskServiceImpl.evaluate_and_persist` with mocked Protocols for portfolio/execution/capital_client; covers: signal NONE → None, has_active_trade → None, nonsensical TP/SL → None + warning log, computed size < min_deal_size → None, happy path → TradeIntent persisted
- `backend/tests/integration/test_capital_client_hedging_refusal.py` — CapitalClient session-init with mock `/accounts/preferences` returning hedgingMode=ON raises `IncompatibleAccountConfig`; with `ALLOW_HEDGING_MODE=true` proceeds with warning log
- `backend/tests/integration/test_settings_dual_flag.py` — `Settings(capital_com_mode="live", live_trading_confirmed=False)` raises ValueError on instantiation
- `backend/tests/.cassettes/capital_com_login.json`
- `backend/tests/.cassettes/capital_com_account_prefs.json` (hedgingMode=OFF + leverages)
- `backend/tests/.cassettes/capital_com_account_prefs_hedging_on.json` (negative test fixture)
- `backend/tests/.cassettes/capital_com_account.json`
- `backend/tests/.cassettes/capital_com_market_us500.json` (dealingRules + snapshot)
- `backend/tests/.cassettes/capital_com_quote_us500.json`
- `backend/tests/.cassettes/capital_com_positions_buy.json` (200 + dealReference)
- `backend/tests/.cassettes/capital_com_positions_sell.json`
- `backend/tests/.cassettes/capital_com_confirms_accepted.json` (with `affectedDeals[0].dealId`)
- `backend/tests/.cassettes/capital_com_confirms_rejected.json` (for FAILED branch)

**New modules — frontend:**

- `frontend/src/api/trades.ts` — `useTradesQuery()` TanStack hook, refetch 30s, stale 10s
- `frontend/src/api/account.ts` — `useAccountQuery()` same pattern
- `frontend/src/pages/TradesPage.tsx` — Card + TradesTable
- `frontend/src/pages/AccountPage.tsx` — Card + 4-metric grid (Metric inlined component)
- `frontend/src/components/TradesTable.tsx` — columns: Created (UTC), Asset, Direction Badge, Size, Entry est., TP/SL, Status Badge, Deal ID (truncated 8 chars + tooltip), Failure reason (italic, only for FAILED)
- `frontend/src/components/AccountCard.tsx` — Metric sub-component
- `frontend/src/components/StatusBadge.tsx` — color map: PENDING=yellow, SENT=blue, CONFIRMED=green, FAILED=red

**Modified modules — backend:**

- `backend/src/shared/config.py` — add `capital_com_api_key`, `capital_com_password`, `capital_com_identifier`, `capital_com_mode: Literal["demo","live"] = "demo"`, `live_trading_confirmed: bool = False`, `max_position_pct: Decimal = Decimal("10.0")`, `allow_hedging_mode: bool = False`. Pydantic `model_validator(mode="after")` raises if `mode=="live" and not live_trading_confirmed` (per ADR-0018).
- `backend/src/orchestrator/services.py` — extend `run_hourly_chain()` with Phase 3: skip-if-no-creds guard → `async with CapitalClient.create(settings) as capital_client` → construct portfolio_svc, execution_svc, risk_svc with shared `session` + `capital_client` → `await portfolio_svc.sync_from_broker()` (invariant) → fetch unprocessed signals via `analysis_svc.list_unprocessed_signals(session, limit=50)` → per-signal try/except: `risk_svc.evaluate_and_persist(signal)` → `analysis_svc.mark_signal_processed(session, signal.id)` always → if intent → `execution_svc.execute(intent)`
- `backend/src/analysis/api.py` — extend Protocol with `list_unprocessed_signals(session, limit) -> list[Signal]` and `mark_signal_processed(session, signal_id) -> None`
- `backend/src/analysis/services.py` — implement those + change `score_and_analyze(news, quote)` signature to accept `quote: Quote` parameter and pass into prompt
- `backend/src/analysis/schemas.py` — `TradeSignal` adds fields `take_profit_price: Decimal`, `stop_loss_price: Decimal`, `entry_price_estimate: Decimal`, `quote_fetched_at: datetime`. Existing `take_profit_pct`/`stop_loss_pct`/`entry_offset_pct` retained as informational metadata only (see Open Questions).
- `backend/src/analysis/adapters/openai.py` — prompt restructured to include "current bid=X, ask=Y" and request absolute prices in JSON output
- `backend/src/dashboard/router.py` — `GET /api/trades?limit=50` → list of TradeDTO; `GET /api/account` → latest AccountSnapshotDTO (404 if none)
- `backend/src/dashboard/dtos.py` — add `TradeDTO`, `AccountSnapshotDTO` (Decimal serialized as string per Pydantic v2 default)
- `backend/pyproject.toml` — add `pytest-cov>=5.0` to dev deps; add `[tool.coverage.run] omit = ["src/**/__init__.py", "alembic/**", "tests/**"]`
- `ops/.env.example` — add `CAPITAL_COM_API_KEY=`, `CAPITAL_COM_IDENTIFIER=`, `CAPITAL_COM_PASSWORD=`, `CAPITAL_COM_MODE=demo`, `LIVE_TRADING_CONFIRMED=false`, `MAX_POSITION_PCT=10.0`, `ALLOW_HEDGING_MODE=false`

**Modified modules — frontend:**

- `frontend/src/App.tsx` — extend `Route` union with `"trades" | "account"`; add Nav links
- `frontend/src/api/client.ts` — no changes (existing `apiFetch<T>` reused)

**Modified — docs:**

- `docs/adr/0012-client-side-order-idempotency.md` — already amended in grilling session (FSM simplified, broker dedup confirmed absent, defensive PENDING-FAILED path documented, retry classification simplified to v1)
- `docs/adr/0016-logs-only-observability.md` — already amended in grilling session (notifier deferred to slice #5, stdout-not-file logging, `event_class: "critical_alert"` marker convention)
- `docs/adr/0023-llm-outputs-absolute-tp-sl-prices.md` — NEW: documents the Q2 decision (LLM produces absolute TP/SL prices, orchestrator passes quote into analysis call, server-side guards in risk validate sides + min_distance)
- `docs/architecture/component-diagrams/execution.md` — add execution + portfolio + risk + shared/clients/capital_com to component diagram
- `README.md` — add `## Setup: Capital.com demo` section (5 steps: register, switch to Demo, generate key, verify hedging mode OFF, fill .env), `## Trigger hourly chain manually` section, `## Troubleshooting` table (`error.null.accountId`, `hedgingMode=ON detected`, missing creds, live-mode dual-flag missing)

**Test boundaries:**
- Wrap test boundary around: `execution.execute(intent)` (testcontainers postgres + respx Capital.com mocks)
- Wrap test boundary around: `orchestrator.run_hourly_chain()` (full Phase 1+2+3 with all external mocks)
- Mock at: `httpx.AsyncClient` via `respx.mock` — never call real Capital.com from pytest
- Pure helpers (`_compute_size`, `_tp_sl_on_correct_side`, `_meets_min_distance`, FSM transitions): unit-test with no I/O, no DB

## Implementation Decisions

- **Order endpoint**: `POST /api/v1/positions` (market order). NOT `/workingorders`. `Signal.entry_offset_pct` from issue 3 retained in DB as informational metadata; not honored in execution. Limit-orders + WS hybrid deferred to slice #2+.
- **TP/SL format on Capital**: absolute via `stopLevel` + `limitLevel` (NOT distance-based). Computed by LLM directly (not by `risk` from pcts).
- **TP/SL source**: LLM emits absolute prices in `TradeSignal.take_profit_price` / `.stop_loss_price`. Orchestrator fetches quote from Capital before each analysis call and passes into prompt. `risk` validates: TP/SL on correct side per direction (BUY: TP > entry, SL < entry), distance ≥ `dealing_rules.min_distance`, else returns None with warning log.
- **Confirmation flow**: bounded retry — `POST /positions` → 200 with `dealReference` → mark SENT (TX1) → `GET /confirms/{ref}` polled 3× with 200ms backoff → ACCEPTED → mark CONFIRMED with `broker_order_id = affectedDeals[0].dealId` (TX2) | REJECTED → mark FAILED with `failure_reason` | still pending after 3 attempts → row stays SENT, log warning, slice #2 WS will reconcile.
- **FSM (`trades.status`)**: `PENDING → SENT → CONFIRMED|FAILED`. Single `FAILED` covers broker REJECTED + network errors + crash recovery. SENT-without-CONFIRMED is terminal-incomplete for issue 4.
- **`broker_deal_reference` vs `broker_order_id`**: two separate nullable columns. `broker_deal_reference` set after `/positions` 200 response. `broker_order_id` set after `/confirms` ACCEPTED with `affectedDeals[0].dealId`. Multi-deal responses (`len(affectedDeals) > 1`) logged as warning, not added as schema column.
- **Idempotency**: NO `client_request_id` column. Three layered UNIQUE constraints: `trade_intents.signal_id` UNIQUE, `trades.intent_id` UNIQUE, `trades(asset) WHERE status IN ('PENDING','SENT','CONFIRMED') AND closed_at IS NULL` partial UNIQUE. Capital.com confirmed (2026-05-14) does not support client-side idempotency keys. Defense-in-depth: partial UNIQUE catches concurrent INSERT race even if FSM check is bypassed.
- **Crash recovery (PENDING-stuck)**: defensive — `execute(intent)` finding existing PENDING for intent → mark FAILED with `failure_reason="abandoned PENDING from prior tick"`, do NOT re-POST. False-FAILED rate accepted on demo; slice #2 WS adds proper reconciliation.
- **Account preferences enforcement**: `CapitalClient.create(...)` calls `GET /accounts/preferences` at session-init. If `hedgingMode != "OFF"` and `ALLOW_HEDGING_MODE != true` → raise `IncompatibleAccountConfig` (boot-fail). Leverages cached from same response. Auto-PUT to /preferences NOT done (modifying user account state without explicit consent is bad practice).
- **Dealing rules cache**: `get_market_details(epic)` lazy-loads on first use, caches in `CapitalClient` instance memory. Refresh on reconnect/relogin.
- **Position sizing formula (tentative, refine in implementation)**: `margin_budget = equity * MAX_POSITION_PCT/100 * confidence` → `notional = margin_budget * dealing_rules.leverage` → `raw_size = notional / quote.mid()` → `size = max(raw_size, dealing_rules.min_deal_size)` rounded to `dealing_rules.deal_size_step`. If after clamp `size < min_deal_size` → return None.
- **Confidence threshold**: NO explicit `MIN_CONFIDENCE` env var. Confidence scales position size; `min_deal_size` clamp is the implicit floor. LLM is responsible for emitting `direction=NONE` for weak signals (prompt engineering territory).
- **CapitalClient lifetime**: orchestrator-scoped (`async with`). Login per tick. CST + X-SECURITY-TOKEN reused for all calls in tick. ~10min CST expiry comfortably exceeds single tick duration.
- **Per-step transactions (ADR-0011)**: `executor.py::execute(intent)` opens 3 short async transactions: TX1 (INSERT PENDING), TX2 (UPDATE PENDING→SENT after `/positions` 200), TX3 (UPDATE SENT→CONFIRMED|FAILED after `/confirms`). HTTP calls happen between TX boundaries, never inside.
- **Settings dual-flag**: Pydantic `model_validator(mode="after")` on `Settings` raises ValueError if `capital_com_mode == "live" and not live_trading_confirmed`. Boot-fail at first `get_settings()` call.
- **Phase 3 graceful skip**: if `settings.capital_com_api_key is None` → log `phase3_skipped_no_capital_creds` and return. Allows analysis-only standalone runs.
- **`signals.processed_at`**: set after every `risk.evaluate_and_persist` (regardless of intent created or skipped). Filters re-processing across ticks.
- **Account snapshots**: append-only INSERT per `sync_from_broker()`. `snapshot_account()` reads latest by `synced_at DESC LIMIT 1`, raises `NoSnapshotError` if empty (NOT a fallback sync — orchestrator owns the invariant of pre-tick sync).
- **AccountSnapshot fields**: `account_id`, `currency`, `balance`, `available`, `profit_loss`, `synced_at`. `equity` is a computed property on the DTO (`balance + profit_loss`), not a stored column.
- **Critical alerts (notifier deferred)**: use `logger.exception("event_name", extra={"event_class": "critical_alert", "module": ..., "context": {...}})`. Slice #5 will introduce `notifier/` and replace at the call site.
- **Asset mapping**: `AssetCode` StrEnum has 6 values (SPY, QQQ, IWM, DIA, GLD, TLT). Only SPY mapped to Capital epic (`US500`, `price_decimals=1` — confirmed during human-in-the-loop step). Unmapped → `UnsupportedAssetError` → risk skips signal with log.
- **`affectedDeals` handling**: take `affectedDeals[0].dealId` as `broker_order_id`. If `len(affectedDeals) > 1` → log warning ("unexpected multi-deal response"). No raw payload stored as column.
- **Trade status type**: `String(16)` + Python `StrEnum`. NOT PG enum (avoids non-transactional `ALTER TYPE` for FSM evolution).
- **Settings location**: single `Settings` class in `shared/config.py` (existing convention). No `execution/config.py` per-module split.
- **Internal DTOs**: frozen `@dataclass(frozen=True)` for `TradeIntentDTO`, `RiskInputs`, `Quote`, `DealingRules`. NOT Pydantic — these are internal-only, no JSON serialization needed.
- **File naming**: `execution/executor.py` (NOT `services.py`) per Q9 decision. Other modules retain `services.py` convention.

## Testing Decisions

- **Unit (zero I/O, zero DB)**: FSM transitions matrix as pure function `(current_status, event) → next_status`; `_compute_size` from synthetic `RiskInputs`; `_tp_sl_on_correct_side` BUY vs SELL truth table; `_meets_min_distance` accept/reject; sizing min_deal_size clamp + deal_size_step rounding.
- **Integration**: testcontainers-postgres (`backend/tests/conftest.py` existing fixture reused) + `respx.mock` for all Capital.com HTTP. NEVER call real Capital from pytest. JSON cassettes hand-crafted in `backend/tests/.cassettes/capital_com_*.json`.
- **Idempotency test**: `execute()` called twice for same `intent_id` → assertion `respx_route.call_count == 1` (POST /positions invoked once); both calls return same Trade row.
- **Partial UNIQUE test pair**: `test_partial_unique_blocks_second_active` (concurrent INSERTs raise IntegrityError) + `test_partial_unique_allows_after_failed` (FAILED row does NOT block subsequent active).
- **Full-chain test**: `orchestrator.run_hourly_chain()` with respx mocks for GDELT (existing cassette pattern) + Ollama (existing) + OpenAI (re-recorded with quote-in-prompt) + Capital.com (new). Asserts row counts in news/llm_calls/signals/trade_intents/trades/account_snapshots.
- **SELL test**: signal cassette with `direction=SELL` → trade row has `take_profit_price < entry_price_estimate` and `stop_loss_price > entry_price_estimate`.
- **Hedging mode refusal test**: CapitalClient session-init with `hedgingMode=ON` cassette raises `IncompatibleAccountConfig`; with `ALLOW_HEDGING_MODE=true` proceeds.
- **Dual-flag boot test**: `Settings(capital_com_mode="live", live_trading_confirmed=False)` constructor raises ValueError; with `live_trading_confirmed=True` succeeds.
- **Risk evaluate test**: `RiskServiceImpl.evaluate_and_persist` with mocked Protocols — covers: NONE direction, has_active_trade, nonsensical TP/SL, sub-min size, happy path.
- **Coverage**: `pytest-cov>=5.0` added; per-module ≥80% measured manually in PR review (`pytest --cov=src --cov-report=term-missing`); no automated per-module gate (issue 5 introduces global `--cov-fail-under=70`).
- **Cassettes**: hand-crafted JSON, not vcrpy. Naming `capital_com_<endpoint>_<scenario>.json`. Recording flow: optional `scripts/discover_capital_epic.sh` opt-in helper; otherwise hand-write.

## Out of Scope

- WS listener for trade-close events (`closed_at`, `closed_price` populated by slice #2). For issue 4: both columns remain NULL.
- SENT-stuck reconciliation (slice #2 WS will query Capital for orphaned positions and rehydrate). For issue 4: SENT-stuck rows just sit; defensive PENDING-FAILED on retry.
- Real risk module (VaR, Kelly, correlations) — slice #8.
- Multi-asset execution. Issue 4 trades only SPY. Other 5 AssetCode values present in enum but unmapped (slice #7 fills them).
- Live trading mode operational changes. Dual-flag boot enforcement is in scope; actual live execution path is not exercised. Slice #10.
- Scheduler container (`hedge1-scheduler`) — issue 5.
- Cancel pending orders, order modification, partial fills — future slices.
- Limit-order working orders + WS-triggered market conversion — slice #2+.
- `notifier/` module + Telegram alerts — slice #5. Issue 4 uses `event_class: "critical_alert"` log marker only.
- `client_request_id` column — deferred until adopting a broker with native idempotency support. Capital.com confirmed not supported.
- In-tick retry on 5xx / network errors — defensive PENDING-FAILED instead. Future slice may add bounded retry.
- Auto-PUT `/accounts/preferences` to enforce hedgingMode=OFF — user must manually fix in Capital UI or curl.
- Persisting raw Capital response payloads (`affectedDeals` JSONB column) — log only.
- `MIN_CONFIDENCE` env var threshold — implicit via size guards.
- `coverage.py` per-module fail_under config — measured-only for issue 4; issue 5 introduces global gate.
- Architecture diagram update beyond execution component — only `docs/architecture/component-diagrams/execution.md` touched.
- Auto-discovery of Capital epic mapping at startup — `asset_mapping.py` is hand-edited; `scripts/discover_capital_epic.sh` is opt-in helper, not boot-time validation.
- Frontend `react-router` migration — hash routing pattern continues (`#/trades`, `#/account`).
- Server-side rendered or websocket-pushed dashboard — TanStack Query polling at 30s suffices.

## Open Questions

- **Retain `take_profit_pct` / `stop_loss_pct` / `entry_offset_pct` columns on `signals` after migration 0009 adds absolute price columns?** Two options surface during implementation: (a) keep both (pct as informational, absolute as authoritative — small storage cost, retains backward compat for existing tests); (b) drop pct columns and compute on read for UI display. Decision deferred to implementation phase per user's "разберёмся по ходу" guidance.
- **Position sizing formula edge cases**: `MAX_POSITION_PCT × confidence × leverage / quote` may produce sizes that round to zero for very low confidence on high-priced instruments. Tentative behavior: `size < min_deal_size → return None` (skip signal). User confirmed "форму по ходу выведем" — exact formula refined during implementation against real Capital responses.
- **CST/X-SECURITY-TOKEN refresh on 401 mid-tick**: rare for hourly tick (CST expires ~10min), but if it happens, should client re-login transparently or propagate `CapitalAuthError`? Defer decision — first implementation tries transparent re-login once, escalates on second failure.
- **Exact Capital epic for SPY**: human-in-the-loop step. `US500` is initial guess; user verifies via Capital UI search or `scripts/discover_capital_epic.sh` opt-in helper before merge.
