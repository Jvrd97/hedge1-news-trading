# Capital.com session + AccountPage — login, dual-flag boot, hedging-mode refusal, portfolio.sync → /api/account → AccountPage

**Type**: human-in-the-loop
**Blocked by**: none
**Estimated**: M (2-6h)
**Source**: `issues/PRD-issue-4-execution-vertical.md` (slice 1 of 3)

Первый кусок Phase-3 фундамента: поднять `shared/clients/capital_com/` достаточно, чтобы залогиниться в demo, прочитать account preferences (с отказом, если `hedgingMode != OFF`), запросить `/accounts` и записать `account_snapshots`. На стороне приложения — модуль `portfolio/` (money-only per ADR-0020) с `sync_from_broker()` + `snapshot_account()`, dashboard endpoint `GET /api/account`, и frontend `AccountPage` с 4-метрик grid (Balance / Available / P&L / Equity). Plus dual-flag boot validator на `Settings` (ADR-0018). Доказывает: ADR-0019 shared-client паттерн, ADR-0018 dual-flag, ADR-0020 portfolio money-only, ADR-0011 per-step TX в `sync_from_broker` (один INSERT — одна TX).

Human-in-the-loop: пользователь заполняет `CAPITAL_COM_*` в `.env` (агент не трогает creds), вручную проверяет, что цифра на `/account` совпадает с балансом в Capital.com UI, и при первом запуске может потребоваться поправить `hedgingMode` через Capital UI или выставить `ALLOW_HEDGING_MODE=true`.

## Vertical Slice Layers

- [ ] **Schema**: миграция `0007_account_snapshots.py` — `id` BIGSERIAL PK, `account_id` String(64) indexed, `currency` String(3), `balance` Numeric(18,4), `available` Numeric(18,4), `profit_loss` Numeric(18,4), `synced_at` TIMESTAMPTZ DEFAULT now() с DESC index. Append-only, reversible downgrade.
- [ ] **Settings**: `backend/src/shared/config.py` — добавить `capital_com_api_key: str | None`, `capital_com_identifier: str | None`, `capital_com_password: SecretStr | None`, `capital_com_mode: Literal["demo","live"] = "demo"`, `live_trading_confirmed: bool = False`, `allow_hedging_mode: bool = False`. Pydantic `model_validator(mode="after")` raises ValueError, если `mode == "live" and not live_trading_confirmed` (ADR-0018).
- [ ] **Service**: `backend/src/shared/clients/capital_com/{__init__,auth,client,errors,schemas}.py`. `CapitalClient` async context manager: `async with CapitalClient.create(settings) as c` логинится `POST /api/v1/session`, кэширует CST + X-SECURITY-TOKEN, на старте дёргает `GET /api/v1/accounts/preferences` → если `hedgingMode != "OFF"` и `allow_hedging_mode != True` → `raise IncompatibleAccountConfig`. Методы: `get_account_preferences()`, `get_account()`. На 401 — однократный transparent re-login, на повторный 401 — `raise CapitalAuthError`. Domain-exceptions: `CapitalAuthError`, `CapitalTransportError`, `IncompatibleAccountConfig`. Pydantic v2 response schemas в `schemas.py` (internal-use, не API DTO).
- [ ] **Service**: `backend/src/portfolio/{__init__,api,models,repo,services}.py`. `PortfolioService` Protocol в `api.py`: `snapshot_account() -> AccountSnapshotDTO` (raises `NoSnapshotError` если пусто), `sync_from_broker() -> AccountSnapshotDTO` (вызывает `capital_client.get_account()`, INSERT row, return DTO). `AccountSnapshotDTO` — frozen `@dataclass`, поле `equity` — computed property `balance + profit_loss`. SQLAlchemy 2.0 model в `models.py` (Mapped/mapped_column).
- [ ] **CLI**: `backend/src/cli/main.py` — добавить typer-команду `sync-account` (open CapitalClient, build PortfolioService, call `sync_from_broker`, print one-line summary). Позволяет триггерить sync без полного hourly chain.
- [ ] **API**: `GET /api/account` → последний snapshot или 404 NoSnapshot. `backend/src/dashboard/router.py` + `dashboard/dtos.py::AccountSnapshotDTO` (Pydantic, Decimal serialized as string). `dashboard/` импортирует `portfolio.api.PortfolioService` — не лезет напрямую в `account_snapshots` (ADR-0003).
- [ ] **UI**: `frontend/src/pages/AccountPage.tsx` + `frontend/src/components/AccountCard.tsx` (inline Metric sub-component) + `frontend/src/api/account.ts` (TanStack Query hook, refetch 30s, stale 10s). `App.tsx` — добавить `"account"` в Route union + Nav link `#/account`. Empty-state: "No account snapshot yet — run `hedge1-cli sync-account`".
- [ ] **Tests**:
  - Unit: settings dual-flag boot (`Settings(capital_com_mode="live", live_trading_confirmed=False)` raises; `=True` succeeds). `_compute_equity` если выделено в helper.
  - Integration (testcontainers-postgres + respx): `CapitalClient.create` с cassette `capital_com_account_prefs_hedging_on.json` raises `IncompatibleAccountConfig`; с `ALLOW_HEDGING_MODE=true` proceeds; `portfolio.sync_from_broker()` INSERTs row each call; `portfolio.snapshot_account()` returns latest by `synced_at DESC`; `NoSnapshotError` при пустой таблице.
  - Frontend: AccountPage smoke (рендерит 4 метрики из mocked fetch).

## Module Map Impact

**New — backend**:
- `backend/src/shared/clients/__init__.py`, `backend/src/shared/clients/capital_com/{__init__,auth,client,errors,schemas}.py`
- `backend/src/portfolio/{__init__,api,models,repo,services}.py`
- `backend/alembic/versions/0007_account_snapshots.py`
- `backend/tests/unit/test_settings_dual_flag.py`
- `backend/tests/integration/test_capital_client_hedging_refusal.py`
- `backend/tests/integration/test_portfolio_sync.py`
- `backend/tests/.cassettes/capital_com_login.json`
- `backend/tests/.cassettes/capital_com_account_prefs.json` (hedgingMode=OFF)
- `backend/tests/.cassettes/capital_com_account_prefs_hedging_on.json`
- `backend/tests/.cassettes/capital_com_account.json`

**New — frontend**:
- `frontend/src/pages/AccountPage.tsx`, `frontend/src/components/AccountCard.tsx`, `frontend/src/api/account.ts`

**Modified — backend**:
- `backend/src/shared/config.py` — новые Capital поля + dual-flag validator
- `backend/src/cli/main.py` — typer-команда `sync-account`
- `backend/src/dashboard/router.py`, `backend/src/dashboard/dtos.py` — `AccountSnapshotDTO` + `GET /api/account`
- `ops/.env.example` — `CAPITAL_COM_API_KEY=`, `CAPITAL_COM_IDENTIFIER=`, `CAPITAL_COM_PASSWORD=`, `CAPITAL_COM_MODE=demo`, `LIVE_TRADING_CONFIRMED=false`, `ALLOW_HEDGING_MODE=false`
- `README.md` — секция `## Setup: Capital.com demo` (register → Demo mode → generate key → check hedging OFF → fill .env)

**Modified — frontend**:
- `frontend/src/App.tsx` — Route union + Nav link

**Test boundary**:
- Wrap test boundary around `portfolio.sync_from_broker()` (testcontainers-postgres + respx Capital.com mocks). Никогда не вызываем реальный Capital.com из pytest.
- Mock at `httpx.AsyncClient` via `respx.mock`.
- Unit: dual-flag Settings — pure Pydantic, no I/O.

## Acceptance

- [ ] `alembic upgrade head` и `alembic downgrade -1` отрабатывают чисто на 0007 (forward + reverse).
- [ ] `Settings(capital_com_mode="live", live_trading_confirmed=False)` → boot fail с понятным сообщением; `=True` — OK.
- [ ] При `CAPITAL_COM_MODE=demo` с реальными creds команда `docker compose run --rm hedge1-cli sync-account` залогинивается в Capital demo, валидирует `hedgingMode=OFF`, INSERTит ровно одну row в `account_snapshots` и печатает summary (`balance=€…, available=…, p_l=…, currency=EUR`).
- [ ] Запуск `sync-account` ещё раз — вторая row, обе видны в DB. `snapshot_account()` возвращает свежайшую по `synced_at DESC`.
- [ ] Если в Capital UI установлен `hedgingMode=ON` и `ALLOW_HEDGING_MODE=false`, любой запуск с CapitalClient → `IncompatibleAccountConfig` с явным сообщением (manual verify через демо-UI).
- [ ] `curl http://localhost:8000/api/account` после `sync-account` возвращает `AccountSnapshotDTO` JSON; до — 404.
- [ ] Браузер `#/account` показывает 4-metric grid (Balance, Available, P&L, Equity), auto-refresh 30s. Цифра Balance совпадает с тем, что видно в Capital.com demo UI (manual visual check).
- [ ] `cd backend && uv run pytest` — все тесты зелёные.
- [ ] `cd backend && uv run mypy --strict src/` — чисто.
- [ ] `cd backend && uv run ruff check src/ tests/` — чисто.
- [ ] `cd frontend && bun tsc --noEmit && bun lint` — чисто.
- [ ] Никаких `# type: ignore` без inline-обоснования. Никаких прямых импортов `portfolio/models|repo|services` из `dashboard/` (только через `portfolio.api`).
- [ ] `ops/.env.example` обновлён; `.env` НЕ закоммичен.

## Out of Scope (для этого slice)

- `place_order`, `get_confirms`, `get_quote`, `get_market_details` на `CapitalClient` — добавятся в 4b и 4c.
- `trade_intents`, `trades` таблицы и весь execution-flow — slice 4c.
- LLM получение quote в prompt + absolute TP/SL — slice 4b.
- Risk module — slice 4c.
- TradesPage — slice 4c.
- `signals.processed_at` и filtering unprocessed — slice 4b.
- Pydantic `MAX_POSITION_PCT` — добавится в 4c.
- ADR-0023 (absolute prices) — slice 4b.
- Re-recording OpenAI cassette с quote — slice 4b.
- Scheduler container — issue 5.
