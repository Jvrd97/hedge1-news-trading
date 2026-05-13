# Execution + portfolio vertical — Capital.com demo trade with TP/SL + FSM + idempotency → /api/trades + /api/account → TradesPage + AccountPage

**Type**: human-in-the-loop
**Blocked by**: [#slice-1-issue-3-analysis-vertical]
**Estimated**: L (>6h)

Самый рискованный vertical: настоящие order'а на Capital.com demo. Каждый сигнал из Issue 3 проходит через `risk` (stub с idempotency-check) → если intent создан → `portfolio.sync_from_broker` обновляет cash/equity → `execution.execute` ставит limit-order с TP/SL через Capital.com → FSM PENDING→SENT→CONFIRMED. Dashboard получает страницы `/trades` и `/account`. Доказывает: shared multi-consumer Capital.com client (ADR-0019), FSM idempotency через `client_request_id` UNIQUE (ADR-0012), partial unique index для skip-if-pending, money-only portfolio (ADR-0020), per-step transactions (ADR-0011).

Human-in-the-loop потому что:
- Необходимо вручную зарегистрировать Capital.com demo аккаунт и получить creds
- При первой записи VCR cassette нужен живой demo (для record-then-replay)
- Нужно вручную проверить точный epic для SPY (US500 / SPX500 / другой) на demo, обновить `asset_mapping.py`
- После первого реального трейда нужна визуальная проверка в Capital.com UI: позиция открыта, TP/SL стоят правильно

## Vertical Slice Layers

- [ ] **Schema**: миграции `0005_trade_intents.py`, `0006_trades.py`, `0007_account_snapshots.py`, `0008_trades_active_per_asset_partial_unique.py` (partial unique index)
- [ ] **Service**: `shared/clients/capital_com/client.py` — async REST client (login session, refresh, `get_account()`, `get_quote(epic)`, `get_market_details(epic)`, `place_order(epic, direction, size, limit_price, tp, sl, client_request_id)`), httpx retry/auth, error mapping в domain exceptions
- [ ] **Service**: `portfolio/services.py` — `snapshot_account()` (read DB latest), `sync_from_broker()` (fetch `/accounts` → upsert snapshot)
- [ ] **Service**: `execution/services.py` — `execute(intent)` FSM, `list_open_trades()`, `list_open_trades_for_asset(asset)` (status IN PENDING, SENT, CONFIRMED with closed_at IS NULL)
- [ ] **Service**: `execution/asset_mapping.py`, `execution/enums.py::AssetCode` (6 codes; в Issue 4 фактически используется только SPY)
- [ ] **Service**: `risk/services.py` — stub: вызывает `execution.list_open_trades_for_asset(signal.asset)` → если непусто → returns None; иначе builds TradeIntent (size = `equity * MAX_POSITION_PCT/100 * confidence / current_quote_mid`, clamp до min step, limit_price/tp/sl рассчитаны из signal pcts)
- [ ] **Service**: orchestrator завершает цепочку — для каждого signal: portfolio.sync_from_broker → risk.evaluate → execution.execute
- [ ] **API**: `GET /api/trades?limit=50`, `GET /api/account` (последний snapshot)
- [ ] **UI**: `TradesPage.tsx` (Table: created_at, asset, direction, size, entry_price, tp_price, sl_price, status Badge, broker_order_id), `AccountPage.tsx` (Card: cash, equity, currency, latest snapshot timestamp)
- [ ] **Tests**: unit (FSM transitions matrix, limit price calc, size calc + min-step rounding, BUY vs SELL TP/SL direction flip); integration (full chain signal → intent → trade с VCR Capital.com; idempotency: execute(intent) дважды → одна row; partial unique index блокирует concurrent active per asset; risk-stub skip когда existing pending; portfolio.sync upserts row)

## Module Map Impact

**New**:
- `backend/alembic/versions/0005_trade_intents.py`
- `backend/alembic/versions/0006_trades.py`
- `backend/alembic/versions/0007_account_snapshots.py`
- `backend/alembic/versions/0008_trades_active_per_asset_partial_unique.py`
- `backend/src/shared/clients/__init__.py`
- `backend/src/shared/clients/capital_com/__init__.py`
- `backend/src/shared/clients/capital_com/client.py`
- `backend/src/shared/clients/capital_com/auth.py`
- `backend/src/shared/clients/capital_com/errors.py`
- `backend/src/shared/clients/capital_com/schemas.py`
- `backend/src/portfolio/__init__.py`, `api.py`, `models.py`, `repo.py`, `services.py`
- `backend/src/execution/__init__.py`, `api.py`, `models.py`, `repo.py`, `services.py`, `asset_mapping.py`, `enums.py`
- `backend/src/risk/__init__.py`, `api.py`, `services.py` (stub)
- `backend/tests/unit/test_fsm.py`
- `backend/tests/unit/test_limit_price.py`
- `backend/tests/unit/test_position_size.py`
- `backend/tests/unit/test_tp_sl_direction.py`
- `backend/tests/integration/test_execution_idempotency.py`
- `backend/tests/integration/test_partial_unique_active.py`
- `backend/tests/integration/test_orchestrator_full_chain.py`
- `backend/tests/integration/test_portfolio_sync.py`
- `backend/tests/.cassettes/capital_com_login.yaml`
- `backend/tests/.cassettes/capital_com_account.yaml`
- `backend/tests/.cassettes/capital_com_quote_us500.yaml`
- `backend/tests/.cassettes/capital_com_place_order_buy.yaml`
- `backend/tests/.cassettes/capital_com_place_order_sell.yaml`
- `frontend/src/api/trades.ts`, `frontend/src/api/account.ts`
- `frontend/src/pages/TradesPage.tsx`, `frontend/src/pages/AccountPage.tsx`
- `frontend/src/components/TradesTable.tsx`, `frontend/src/components/AccountCard.tsx`
- `frontend/src/components/StatusBadge.tsx` (PENDING/SENT/CONFIRMED/FAILED colors)

**Modified**:
- `backend/src/orchestrator/services.py` — теперь полный hourly chain
- `backend/src/dashboard/router.py` — `GET /api/trades`, `GET /api/account`
- `backend/src/dashboard/dtos.py` — `TradeDTO`, `AccountSnapshotDTO`
- `ops/.env.example` — `CAPITAL_COM_API_KEY`, `CAPITAL_COM_IDENTIFIER`, `CAPITAL_COM_PASSWORD`, `CAPITAL_COM_MODE=demo`, `MAX_POSITION_PCT=10.0`
- `frontend/src/App.tsx` — routes для `/trades`, `/account`
- `README.md` — секция про регистрацию Capital.com demo, заполнение .env, важность `CAPITAL_COM_MODE=demo`

**Test boundary**:
- Unit: FSM как чистая функция от `(current_status, event) -> next_status`; price/size calcs от чистых inputs
- Integration: wrap around `execution.execute(intent)` с testcontainers-postgres и VCR Capital.com; полный chain через `orchestrator.run_hourly_chain` с VCR для всех external'ов (GDELT + Ollama + OpenAI + Capital.com)

## Acceptance

- [ ] Все 4 миграции применяются и откатываются без ошибок
- [ ] Partial unique index `trades_active_per_asset` создан; попытка INSERT'нуть второй active trade на тот же asset падает с UNIQUE violation
- [ ] `docker compose run --rm hedge1-cli hourly-chain` (с заполненными Capital.com creds в .env) выполняет полный chain: news → signal → trade
- [ ] После первого signal с `direction != NONE`: `trade_intents` row создан, `trades` row создан со status переходящим PENDING → SENT → CONFIRMED, `broker_order_id` non-null
- [ ] Реальная позиция видна в Capital.com demo UI с правильными TP и SL (визуальная проверка человеком)
- [ ] Повторный запуск `hourly-chain` сразу: для того же signal не создаётся второй trade (idempotency через `client_request_id` UNIQUE) И risk-stub блокирует новый intent для asset с existing active trade
- [ ] `account_snapshots` имеет row с реальными cash и equity из Capital.com
- [ ] `curl http://localhost:8000/api/trades` и `/api/account` возвращают JSON
- [ ] Браузер `/trades` показывает таблицу с цветными status badges; `/account` показывает Card с balance
- [ ] SELL direction: тест с replay'нутым signal direction=SELL → trade открыт как short, TP ниже entry, SL выше entry
- [ ] Coverage по `backend/src/execution/`, `backend/src/portfolio/`, `backend/src/risk/`, `backend/src/shared/clients/capital_com/` >= 80%
- [ ] `mypy --strict`, `ruff`, frontend `tsc`+`lint` — чисто
- [ ] No new `any` / `# type: ignore` без обоснования

## Out of Scope (для этого slice)

- WS listener для trade-close events — `closed_at`, `closed_price` остаются NULL (slice #2)
- Real risk module — только stub (slice #8)
- Multi-asset execution — реально торгуется только SPY (slice #7)
- Live trading mode (slice #10)
- Scheduler container — пока ручной trigger через CLI (Issue 5)
- Cancel pending orders — только skip-if-pending (slice future)
- Order modification / partial fills handling (slice future)
