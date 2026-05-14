# Execution + risk vertical — trade_intents/trades schema + FSM PENDING→SENT→CONFIRMED|FAILED + Capital place_order/confirms + partial UNIQUE + risk.evaluate_and_persist + orchestrator Phase 3 + /api/trades → TradesPage

**Type**: human-in-the-loop
**Blocked by**: [#slice-1-issue-4a-capital-session-and-account, #slice-1-issue-4b-quote-driven-llm-absolute-prices]
**Estimated**: L (>6h)
**Source**: `issues/PRD-issue-4-execution-vertical.md` (slice 3 of 3)

Финальный и самый рискованный vertical Phase 3: реальные market-orders на Capital.com demo. На каждый unprocessed signal с `direction != NONE` orchestrator вызывает `risk.evaluate_and_persist(signal)` → если intent → `execution.execute(intent)` → `POST /api/v1/positions` (market order с absolute `stopLevel` + `limitLevel`) → `GET /api/v1/confirms/{dealReference}` polled 3× с 200ms backoff → FSM `PENDING → SENT → CONFIRMED|FAILED`. Idempotency — через три layered UNIQUE constraint'а (без `client_request_id` колонки). TradesPage показывает таблицу с status Badge. Доказывает: ADR-0011 (per-step TX), ADR-0012 refined (FSM + DB-only idempotency), ADR-0019 (`place_order` через shared client), ADR-0018 (демо-only enforcement в действии), ADR-0023 (LLM absolute prices теперь реально исполняются).

Human-in-the-loop: пользователь верифицирует реальный epic для SPY (`US500` — initial guess) через Capital UI search или `scripts/discover_capital_epic.sh`, после первого реального trade — визуальная проверка в Capital.com demo UI (позиция открыта, TP/SL стоят правильно, размер совпадает).

## Vertical Slice Layers

- [ ] **Schema**: 3 миграции, все reversible —
  - `0005_trade_intents.py`: `id` UUIDv4 PK, `signal_id` UUID FK → signals UNIQUE, `asset` String(8), `direction` String(8), `size` Numeric(18,6), `take_profit_price` Numeric(18,4), `stop_loss_price` Numeric(18,4), `entry_price_estimate` Numeric(18,4), `created_at` TIMESTAMPTZ.
  - `0006_trades.py`: `id` BIGSERIAL PK, `intent_id` UUID FK → trade_intents UNIQUE, `asset`, `direction`, `size`, `entry_price_estimate`, `take_profit_price`, `stop_loss_price`, `status` String(16), `broker_deal_reference` String(64) nullable, `broker_order_id` String(64) nullable, `failure_reason` Text nullable, `closed_at` TIMESTAMPTZ nullable, `closed_price` Numeric(18,4) nullable, `created_at`. **NO** `client_request_id` (ADR-0012 refined).
  - `0008_trades_active_per_asset_partial_unique.py`: `CREATE UNIQUE INDEX trades_active_per_asset ON trades (asset) WHERE status IN ('PENDING','SENT','CONFIRMED') AND closed_at IS NULL`.
- [ ] **Settings**: `backend/src/shared/config.py` — добавить `max_position_pct: Decimal = Decimal("10.0")`. Env: `MAX_POSITION_PCT=10.0`. Добавить в `ops/.env.example`.
- [ ] **Service**: расширить `backend/src/shared/clients/capital_com/client.py` — `place_order(epic, direction, size, stop_level, limit_level) -> PlaceOrderResponse` (`POST /api/v1/positions` market order с `stopLevel` + `limitLevel`), `get_confirms(deal_reference) -> ConfirmsResponse`. Ошибки map в `CapitalRejectedError` (4xx с known reason) и `CapitalTransportError` (5xx / network).
- [ ] **Service**: `backend/src/execution/{__init__,api,executor,models,repo,asset_mapping,enums}.py`. `enums.py`: `AssetCode` StrEnum (SPY, QQQ, IWM, DIA, GLD, TLT — 6 значений), `TradeStatus` StrEnum (PENDING, SENT, CONFIRMED, FAILED), `Direction` re-import или local. `asset_mapping.py`: `ASSET_TO_CAPITAL: dict[AssetCode, CapitalEpic]` — только SPY (`epic="US500"`, `price_decimals=1`, user-confirmed); `resolve_epic(asset)` raises `UnsupportedAssetError`. `executor.py::ExecutionServiceImpl`: `execute(intent) -> Trade` (FSM PENDING → SENT → CONFIRMED|FAILED, 3 per-step TX, defensive PENDING-found → FAILED), `has_active_trade_for_asset(asset) -> bool`, `list_open_trades() -> list[Trade]`. `api.py`: Protocol с этими тремя методами. Pure helpers (если нужны для retry-классификации) — top-level в `executor.py`.
- [ ] **Service**: `backend/src/risk/{__init__,api,services}.py`. `RiskServiceImpl` (stateful per Q9-B PRD): constructor `(session, portfolio: PortfolioService, execution: ExecutionService, capital_client: CapitalClient, max_position_pct: Decimal)`. Метод `evaluate_and_persist(signal: SignalDTO) -> TradeIntent | None`. Логика: `direction==NONE` → None; `execution.has_active_trade_for_asset` → None; собрать `RiskInputs` (equity из portfolio.snapshot_account, quote+dealing_rules из capital_client); `_tp_sl_on_correct_side(intent_direction, entry, tp, sl)` → если False → None + warning log; `_meets_min_distance(entry, tp, sl, dealing_rules.min_distance)` → если False → None + warning log; `size = _compute_size(equity, max_position_pct, confidence, leverage, quote.mid())` clamped к `min_deal_size` + rounded по `deal_size_step`; если `size < min_deal_size` → None; INSERT `TradeIntent` row → return DTO. Pure helpers `_compute_size`, `_tp_sl_on_correct_side`, `_meets_min_distance` — top-level в `services.py` (unit-testable без mocking).
- [ ] **Service**: `backend/src/orchestrator/services.py` — Phase 3 wiring. Polностью: skip-if `settings.capital_com_api_key is None` (log `phase3_skipped_no_capital_creds`, return) → `async with CapitalClient.create(settings) as capital_client` → construct `portfolio_svc`, `execution_svc`, `risk_svc` с shared `session` + `capital_client` → `await portfolio_svc.sync_from_broker()` ровно один раз → `signals = await analysis_svc.list_unprocessed_signals(session, limit=50)` → per-signal try/except (catch `Exception` — log via `logger.exception("phase3_signal_failed", extra={"event_class": "critical_alert", "module": "orchestrator", "signal_id": ...})` per ADR-0016 amended): `intent = await risk_svc.evaluate_and_persist(signal)` → `await analysis_svc.mark_signal_processed(session, signal.id)` ВСЕГДА (даже если intent is None) → если intent → `await execution_svc.execute(intent)`.
- [ ] **API**: `GET /api/trades?limit=50` → list[TradeDTO] (sorted `created_at DESC`). `dashboard/dtos.py::TradeDTO` (Pydantic, Decimal as str). `dashboard/` импортирует `execution.api.ExecutionService.list_open_trades` или новый `list_recent_trades(limit)` — никакого прямого SQL по `trades`.
- [ ] **UI**:
  - `frontend/src/pages/TradesPage.tsx` — Card + `TradesTable`.
  - `frontend/src/components/TradesTable.tsx` — колонки: Created (UTC), Asset, Direction Badge, Size, Entry est., TP/SL, Status Badge, Deal ID (truncated 8 chars + tooltip), Failure reason (italic, только для FAILED).
  - `frontend/src/components/StatusBadge.tsx` — discriminated union map: PENDING=yellow, SENT=blue, CONFIRMED=green, FAILED=red.
  - `frontend/src/api/trades.ts` — `useTradesQuery()` TanStack, refetch 30s, stale 10s.
  - `frontend/src/App.tsx` — Route union + `"trades"` + Nav link `#/trades`.
- [ ] **ADR amendments**: `docs/adr/0012-client-side-order-idempotency.md` — Status: Accepted (refined per PRD: FSM simplified, broker dedup absent, defensive PENDING-FAILED). `docs/adr/0016-logs-only-observability.md` — Status: Accepted (amended: notifier deferred to slice #5, stdout-not-file, `event_class: "critical_alert"` marker).
- [ ] **Docs**: `docs/architecture/component-diagrams/execution.md` — добавить execution + portfolio + risk + shared/clients/capital_com в C4 component diagram. `README.md` — секции `## Trigger hourly chain manually`, `## Troubleshooting` (table: `error.null.accountId`, `hedgingMode=ON detected`, missing creds, live-mode dual-flag missing).
- [ ] **Tests**:
  - Unit (zero I/O): `test_fsm.py` (transitions matrix `(status, event) → next_status`), `test_position_size.py` (`_compute_size` против synthetic equity/leverage/quote + min_deal_size clamp + deal_size_step rounding), `test_tp_sl_direction.py` (BUY: TP>entry, SL<entry; SELL: flipped; reject nonsensical), `test_min_distance_validation.py` (accept/reject per `dealing_rules.min_distance`).
  - Integration (testcontainers-postgres + respx): `test_execution_idempotency.py` (`execute()` called twice for same intent → ровно один `respx`-recorded `POST /positions`, обе возвращают same Trade row), `test_partial_unique_active.py` (concurrent INSERT same asset → IntegrityError matching `trades_active_per_asset`), `test_partial_unique_allows_after_failed.py` (FAILED row НЕ блокирует новый active), `test_risk_evaluate.py` (mocked Protocols — NONE direction → None; has_active_trade → None; nonsensical TP/SL → None+warning; size<min → None; happy path → TradeIntent persisted), `test_orchestrator_full_chain.py` (Phase 1+2+3 с respx GDELT + Ollama + OpenAI (re-recorded) + Capital login/preferences/market/positions/confirms, asserts row counts по всем таблицам), `test_sell_replay.py` (signal direction=SELL → trade с `take_profit_price < entry_price_estimate AND stop_loss_price > entry_price_estimate`).

## Module Map Impact

**New — backend**:
- `backend/src/execution/{__init__,api,executor,models,repo,asset_mapping,enums}.py`
- `backend/src/risk/{__init__,api,services}.py`
- `backend/alembic/versions/{0005_trade_intents,0006_trades,0008_trades_active_per_asset_partial_unique}.py`
- `backend/tests/unit/{test_fsm,test_position_size,test_tp_sl_direction,test_min_distance_validation}.py`
- `backend/tests/integration/{test_execution_idempotency,test_partial_unique_active,test_partial_unique_allows_after_failed,test_risk_evaluate,test_orchestrator_full_chain,test_sell_replay}.py`
- `backend/tests/.cassettes/{capital_com_positions_buy,capital_com_positions_sell,capital_com_confirms_accepted,capital_com_confirms_rejected}.json`
- `docs/adr/0023-llm-outputs-absolute-tp-sl-prices.md` (если ещё не accepted в 4b — закрываем здесь)
- `docs/architecture/component-diagrams/execution.md`
- `scripts/discover_capital_epic.sh` (opt-in helper)

**Modified — backend**:
- `backend/src/shared/clients/capital_com/client.py` — `place_order`, `get_confirms`
- `backend/src/shared/clients/capital_com/errors.py` — `CapitalRejectedError`, `CapitalTransportError`
- `backend/src/shared/clients/capital_com/schemas.py` — request/response models для positions + confirms
- `backend/src/shared/config.py` — `max_position_pct`
- `backend/src/orchestrator/services.py` — Phase 3 wiring
- `backend/src/dashboard/router.py`, `backend/src/dashboard/dtos.py` — `TradeDTO` + `GET /api/trades`
- `ops/.env.example` — `MAX_POSITION_PCT=10.0`
- `docs/adr/0012-client-side-order-idempotency.md` → Accepted (refined)
- `docs/adr/0016-logs-only-observability.md` → Accepted (amended)
- `README.md` — setup/trigger/troubleshooting sections

**Modified — frontend**:
- `frontend/src/pages/TradesPage.tsx`, components `TradesTable.tsx`, `StatusBadge.tsx`, `frontend/src/api/trades.ts`
- `frontend/src/App.tsx` — Route + Nav

**Test boundary**:
- Pure helpers (`_compute_size`, `_tp_sl_on_correct_side`, `_meets_min_distance`, FSM transitions): unit-test без I/O / DB.
- Wrap test boundary around `execution.execute(intent)` (testcontainers-postgres + respx Capital.com mocks).
- Wrap test boundary around `orchestrator.run_hourly_chain()` (full Phase 1+2+3 с respx для GDELT, Ollama, OpenAI, Capital login/preferences/market/quote/positions/confirms). НИКОГДА не вызываем реальный Capital из pytest.
- Mock at `httpx.AsyncClient` через `respx.mock`. Cassettes — hand-crafted JSON в `backend/tests/.cassettes/`.

## Acceptance

- [ ] Все 3 миграции (`0005`, `0006`, `0008`) применяются `alembic upgrade head` чисто, `alembic downgrade -1` ×3 раз — чисто, без data corruption.
- [ ] Partial UNIQUE index `trades_active_per_asset` существует с predicate `WHERE status IN ('PENDING','SENT','CONFIRMED') AND closed_at IS NULL` (`\d+ trades` в psql подтверждает).
- [ ] Test `test_partial_unique_blocks_second_active` — два concurrent INSERT'а для одного asset поднимают `IntegrityError` matching `trades_active_per_asset`.
- [ ] Test `test_partial_unique_allows_after_failed` — FAILED row НЕ блокирует следующий active.
- [ ] `docker compose run --rm hedge1-cli hourly-chain` с валидными `.env` отрабатывает Phase 1 → Phase 2 (с quote-in-prompt из 4b) → Phase 3 (portfolio.sync → risk.evaluate → execution.execute) без uncaught exceptions.
- [ ] После первого тика с `direction != NONE`: `trade_intents` row создан; `trades` row прошёл PENDING → SENT → CONFIRMED; `broker_deal_reference` И `broker_order_id` оба non-null; `signals.processed_at` set; `account_snapshots` имеет 1 fresh row.
- [ ] Реальная позиция видна в Capital.com demo UI с TP/SL равными `signals.take_profit_price` / `signals.stop_loss_price` (manual visual check).
- [ ] Re-run `hourly-chain` сразу: ноль второго `trade` (либо `processed_at` фильтрация, либо `has_active_trade_for_asset` block); risk-stub не создаёт второй intent для того же asset.
- [ ] SELL replay: signal с `direction=SELL` → trade открыт как short, `take_profit_price < entry_price_estimate`, `stop_loss_price > entry_price_estimate`.
- [ ] `curl http://localhost:8000/api/trades?limit=50` → JSON list of TradeDTO.
- [ ] Браузер `#/trades` показывает таблицу с 4-color StatusBadge (yellow/blue/green/red); `#/account` (из 4a) и `#/signals` (из 4b) продолжают работать; обе страницы auto-refresh 30s.
- [ ] `cd backend && uv run pytest --cov=src --cov-report=term-missing` — все тесты зелёные; per-module coverage ≥80% для `execution/`, `portfolio/`, `risk/`, `shared/clients/capital_com/` (eyeballed в PR review; auto-gate откладывается до issue 5).
- [ ] `cd backend && uv run mypy --strict src/` — чисто.
- [ ] `cd backend && uv run ruff check src/ tests/` — чисто.
- [ ] `cd frontend && bun tsc --noEmit && bun lint` — чисто.
- [ ] Никаких `# type: ignore` без inline-обоснования; никаких magic numbers (200ms retry, 3 retries, 4 status colors — все named constants); `errors` таблицы НЕТ (ADR-0016).
- [ ] Никаких прямых импортов `execution/models|repo` или `risk/services` из `dashboard/` или других модулей (grep clean); только через `*.api`.
- [ ] ADR-0012, ADR-0016, ADR-0023 — все в Status: Accepted; component-diagram `execution.md` отрисован; README troubleshooting заполнен.

## Out of Scope (для этого slice)

- WS listener для trade-close events (`closed_at`, `closed_price` populated) — slice #2 (post-tracer).
- SENT-stuck reconciliation — slice #2 WS.
- Real risk module (VaR, Kelly, correlations) — slice #8.
- Multi-asset execution: только SPY mapped в `asset_mapping.py`. QQQ/IWM/DIA/GLD/TLT — в enum но unmapped, raise `UnsupportedAssetError` (slice #7).
- Live trading mode — dual-flag boot enforced (4a), но `execute()` против live не exercised. Slice #10.
- Cancel pending orders, order modification, partial fills.
- Limit-order working orders + WS-triggered conversion.
- `notifier/` module + Telegram alerts — slice #5 (issue 5). В этом slice — только `event_class: "critical_alert"` log marker.
- `client_request_id` колонка — отложена до брокера с native idempotency.
- In-tick retry на 5xx — defensive PENDING-FAILED вместо retry.
- Auto-PUT `/accounts/preferences` для enforce hedgingMode=OFF — manual fix.
- Persist raw Capital response payloads (`affectedDeals` JSONB) — log only.
- `MIN_CONFIDENCE` env var — implicit через `min_deal_size` clamp.
- Auto-coverage `--cov-fail-under=70` global gate — issue 5.
- `coverage.py` per-module fail_under — measured-only здесь.
- Frontend `react-router` migration — hash routing продолжается.
- Auto-discovery Capital epic mapping — `asset_mapping.py` hand-edited.
- Scheduler container `hedge1-scheduler` — issue 5.
