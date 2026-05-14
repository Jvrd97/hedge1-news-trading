# Quote-in-prompt + absolute TP/SL on signals — get_quote + get_market_details + LLM prompt rewrite + signals 0009 migration + SignalsPage extension

**Type**: AFK
**Blocked by**: [#slice-1-issue-4a-capital-session-and-account]
**Estimated**: M (2-6h)
**Source**: `issues/PRD-issue-4-execution-vertical.md` (slice 2 of 3)

Готовит signal-сторону к Phase 3: LLM теперь получает свежий quote от Capital.com и эмитит **абсолютные** `take_profit_price` / `stop_loss_price` / `entry_price_estimate` (не проценты). На signals добавляются нужные колонки + `processed_at` для filtering unprocessed (исключает re-evaluation в следующем тике). `CapitalClient` расширяется методами `get_quote(epic)` и `get_market_details(epic)` (cached `dealing_rules` per-instance). SignalsPage начинает рендерить эти абсолютные цены. Доказывает: ADR-0003 (analysis по-прежнему чист от broker — quote передаётся параметром), ADR-0023 (новый ADR в этом slice), cache `dealing_rules` per-CapitalClient instance.

AFK: новых external creds-требований нет (creds уже залиты в 4a), все cassettes hand-craftable, OpenAI cassette перезаписывается через respx replay-then-record паттерн. Никаких order-side-effects — это всё ещё чтение из broker'а + изменение LLM prompt'а.

## Vertical Slice Layers

- [ ] **Schema**: миграция `0009_signals_absolute_prices_and_processed_at.py` — ALTER signals: ADD `take_profit_price Numeric(18,4) NULL`, `stop_loss_price Numeric(18,4) NULL`, `entry_price_estimate Numeric(18,4) NULL`, `quote_fetched_at TIMESTAMPTZ NULL`, `processed_at TIMESTAMPTZ NULL`. CREATE INDEX `idx_signals_unprocessed ON signals(created_at) WHERE processed_at IS NULL`. Reversible downgrade. Pct-колонки (`take_profit_pct`, `stop_loss_pct`, `entry_offset_pct`) сохраняем как informational metadata — НЕ удаляем в этой миграции.
- [ ] **Service**: расширить `backend/src/shared/clients/capital_com/client.py` — `get_quote(epic) -> Quote` (`GET /api/v1/prices/{epic}?resolution=MINUTE&max=1` или `/markets/{epic}/snapshot` — выбрать тот, что возвращает текущие bid/ask без таймсерии), `get_market_details(epic) -> MarketDetails` (`GET /api/v1/markets/{epic}` — кэшируется per-instance lazy-on-first-use, refresh на reconnect/relogin). `Quote`, `DealingRules`, `MarketDetails` — frozen `@dataclass`, internal DTOs.
- [ ] **Service**: `backend/src/analysis/api.py` — Protocol получает два новых метода: `list_unprocessed_signals(session: AsyncSession, limit: int = 50) -> list[SignalDTO]` (`WHERE processed_at IS NULL` ORDER BY `created_at`), `mark_signal_processed(session: AsyncSession, signal_id) -> None`. Существующий `score_and_analyze(news, ...)` меняет сигнатуру на `score_and_analyze(news: list[NewsItem], quote: Quote) -> TradeSignal | None` (quote передаётся, но `analysis/` НЕ импортирует `shared.clients.capital_com` — quote приходит из orchestrator'а как параметр; типизируется через локальный `analysis/schemas.py::Quote` либо общий `shared/dto/quote.py`, выбрать минимально-инвазивный путь).
- [ ] **Service**: `backend/src/analysis/services.py` — реализовать новые методы Protocol'а; в `score_and_analyze` передавать quote в адаптер.
- [ ] **Service**: `backend/src/analysis/adapters/openai.py` — prompt переписан, чтобы включать `"Current market: bid={quote.bid}, ask={quote.ask}, mid={quote.mid()}, fetched_at={quote.fetched_at}"` и требовать в JSON-выход `take_profit_price` / `stop_loss_price` / `entry_price_estimate` (absolute prices). Pydantic `TradeSignal` (analysis/schemas.py) пополняется этими полями + `quote_fetched_at`. Pct-поля retain как informational metadata (см. Open Questions в PRD: option (a) — keep both).
- [ ] **Service**: `backend/src/orchestrator/services.py` — Phase 2 теперь: per AssetCode → `quote = await capital_client.get_quote(epic)` → `await analysis_svc.score_and_analyze(news, quote)`. Если `settings.capital_com_api_key is None` → log `phase2_skipped_no_capital_creds` и return. (Полный Phase 3 wiring живёт в 4c — здесь только подготовка Phase 2.)
- [ ] **ADR**: `docs/adr/0023-llm-outputs-absolute-tp-sl-prices.md` — Status: Accepted; context (LLM в issue 3 эмитил pct; Capital требует absolute), decision (LLM сам считает absolute с quote'ом в prompt'е; risk валидирует side + min_distance в 4c), consequences (re-recording cassette; pct-колонки retained для backward-compat).
- [ ] **API**: `GET /api/signals` — DTO обновлено: добавить `take_profit_price`, `stop_loss_price`, `entry_price_estimate`, `quote_fetched_at`, `processed_at` (все nullable для signals, созданных до миграции).
- [ ] **UI**: `frontend/src/pages/SignalsPage.tsx` — добавить колонки `TP price`, `SL price`, `Entry est.`, badge "processed" (зелёный если `processed_at != null`), показывать abs-цены приоритетно, pct — в tooltip.
- [ ] **Tests**:
  - Integration: `score_and_analyze(news, quote)` с respx-мокнутым OpenAI (re-recorded cassette `analysis_openai_with_quote.json`) — TradeSignal содержит абс цены и `quote_fetched_at`.
  - Integration: `list_unprocessed_signals` фильтрует `processed_at IS NULL`; `mark_signal_processed` ставит timestamp.
  - Integration: `CapitalClient.get_market_details` cached per-instance — второй вызов не дёргает HTTP (respx call_count == 1).
  - Integration: `CapitalClient.get_quote` парсит cassette `capital_com_quote_us500.json` → `Quote(bid, ask, fetched_at)`.
  - Unit: `Quote.mid()` = (bid + ask) / 2.
  - Frontend: SignalsPage snapshot с новыми колонками.

## Module Map Impact

**New — backend**:
- `backend/alembic/versions/0009_signals_absolute_prices_and_processed_at.py`
- `backend/tests/integration/test_analysis_with_quote.py`
- `backend/tests/integration/test_analysis_unprocessed_filter.py`
- `backend/tests/integration/test_capital_market_details_cache.py`
- `backend/tests/.cassettes/capital_com_quote_us500.json`
- `backend/tests/.cassettes/capital_com_market_us500.json` (dealingRules + snapshot)
- `backend/tests/.cassettes/analysis_openai_with_quote.json` (re-recorded)
- `docs/adr/0023-llm-outputs-absolute-tp-sl-prices.md`

**Modified — backend**:
- `backend/src/shared/clients/capital_com/client.py` — `get_quote`, `get_market_details` (с cache)
- `backend/src/shared/clients/capital_com/schemas.py` — `MarketDetails`, `DealingRules` parser
- `backend/src/analysis/api.py` — Protocol extension
- `backend/src/analysis/services.py`, `backend/src/analysis/adapters/openai.py` — quote-aware
- `backend/src/analysis/schemas.py` — `TradeSignal` новые поля; `Quote` (или re-export из shared)
- `backend/src/analysis/models.py` — Mapped columns для новых signal-полей
- `backend/src/orchestrator/services.py` — Phase 2 quote-pre-fetch + skip-if-no-creds
- `backend/src/dashboard/dtos.py`, `backend/src/dashboard/router.py` — SignalDTO с новыми полями

**Modified — frontend**:
- `frontend/src/pages/SignalsPage.tsx`, `frontend/src/api/signals.ts` (type update)

**Test boundary**:
- Wrap test boundary around `analysis.score_and_analyze(news, quote)` (respx OpenAI mock, no DB). Quote — synthetic frozen dataclass, не нужен реальный CapitalClient.
- Wrap test boundary around `CapitalClient.get_market_details` (respx, no DB).
- Wrap test boundary around `orchestrator.run_hourly_chain` Phase 1 + Phase 2 (testcontainers + respx GDELT + Ollama + OpenAI + Capital quote/market). Phase 3 ещё не существует.

## Acceptance

- [ ] `alembic upgrade head` / `alembic downgrade -1` отрабатывает на 0009 чисто (forward + reverse, без data loss для существующих signals — все новые колонки nullable).
- [ ] `idx_signals_unprocessed` существует с predicate `WHERE processed_at IS NULL` (verify через `\d+ signals` в psql).
- [ ] `docker compose run --rm hedge1-cli hourly-chain` с реальными creds: Phase 2 теперь вызывает `get_quote(US500)` ДО OpenAI; в OpenAI prompt'е виден реальный bid/ask (manual log inspect через `docker compose logs hedge1-cli`); полученный `TradeSignal` имеет non-null `take_profit_price`, `stop_loss_price`, `entry_price_estimate`, `quote_fetched_at`; signal rows в DB заполнены этими полями.
- [ ] `analysis_svc.list_unprocessed_signals(limit=50)` возвращает только signals с `processed_at IS NULL`.
- [ ] Браузер `#/signals` показывает новые колонки TP/SL absolute prices и entry est.; processed badge корректно мигает.
- [ ] `curl http://localhost:8000/api/signals` возвращает SignalDTO с пятью новыми полями.
- [ ] Второй `get_market_details(epic)` в одном CapitalClient instance — без HTTP (respx call_count==1 в тесте).
- [ ] `analysis/` модуль НЕ импортирует `shared.clients.capital_com.*` напрямую (grep: `grep -r "from src.shared.clients" backend/src/analysis/` — пусто). Quote приходит как параметр через orchestrator.
- [ ] `cd backend && uv run pytest` — все тесты зелёные, включая re-recorded OpenAI cassette.
- [ ] `cd backend && uv run mypy --strict src/` — чисто.
- [ ] `cd backend && uv run ruff check src/ tests/` — чисто.
- [ ] `cd frontend && bun tsc --noEmit && bun lint` — чисто.
- [ ] ADR-0023 в Status: Accepted.
- [ ] Никаких новых `# type: ignore` без inline-обоснования; никаких magic numbers (resolution / decimals — named constants).

## Out of Scope (для этого slice)

- `place_order`, `get_confirms` на CapitalClient — slice 4c.
- Schema для `trade_intents`, `trades`, partial UNIQUE — slice 4c.
- Risk + Execution модули — slice 4c.
- TradesPage — slice 4c.
- `MAX_POSITION_PCT`, sizing helpers — slice 4c.
- Орchestrator Phase 3 wiring (risk → execution) — slice 4c.
- Удаление pct-колонок из `signals` — оставляем как informational; решение по drop'у — будущий slice.
- Auto-discovery Capital epic mapping — `US500` hardcoded в `asset_mapping.py` (фактически добавится в 4c).
- WS quote feed — будущий slice.
- 401 transparent re-login на mid-tick (всё ещё simple flow; реализовано в 4a достаточно).
- Scheduler container — issue 5.
