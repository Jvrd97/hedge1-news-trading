# Analysis vertical — Qwen filter + GPT-4o → `llm_calls` + `signals` → /api/signals → SignalsPage

**Type**: AFK
**Blocked by**: [#slice-1-issue-2-news-vertical]
**Estimated**: L (>6h)

Vertical через `analysis/` модуль. Каждая news, которую ингестировал Issue 2, проходит через Qwen (relevance filter) → если passed → GPT-4o (json_schema TradeSignal) → clamp → запись в `signals`. Логирование каждого LLM-вызова в `llm_calls` для cost cap (ADR-0015). Dashboard получает страницу `/signals` с direction, confidence, reasoning, исходной новостью. Доказывает: cross-module Protocol API `orchestrator → analysis.score_and_analyze(news)`, dual-LLM pipeline, json_schema structured outputs, clamp safety, cost accounting.

## Vertical Slice Layers

- [ ] **Schema**: миграции `0003_llm_calls.py` + `0004_signals.py`. `llm_calls` с FK на `news.id`, `signals` с FK на `news.id`.
- [ ] **Service**: `analysis/services.py::score_and_analyze(news)` — Qwen filter → cost cap check → GPT-4o call → clamp → return `TradeSignal | None`
- [ ] **Service**: `analysis/adapters/qwen.py` — Ollama HTTP client, `format="json"`, fail-closed
- [ ] **Service**: `analysis/adapters/openai.py` — OpenAI client с `response_format={"type":"json_schema",...}`, structured outputs
- [ ] **Service**: `analysis/schemas.py` — Pydantic `TradeSignal` (direction, confidence, entry_offset_pct, take_profit_pct, stop_loss_pct, reasoning); clamp ranges как module-level constants
- [ ] **Service**: orchestrator расширяется — для каждой свежей news вызывает `analysis.score_and_analyze`, если результат не None → пишет signals row
- [ ] **API**: `GET /api/signals?limit=50` — последние signals с joined news.title и news.url
- [ ] **UI**: `SignalsPage.tsx` — shadcn Table колонки `created_at`, `news_title`, `asset`, `direction` (Badge BUY/SELL/NONE с цветами), `confidence` (progress bar), `reasoning` (truncated, expand on click)
- [ ] **Tests**: unit (clamp logic для всех 4 numeric fields, TradeSignal Pydantic валидация, cost cap accounting); integration (full pipeline news → Qwen-replay → GPT-replay → signals row через VCR; Qwen-down → fail-closed; cost cap exceeded → skip + budget_exceeded row)

## Module Map Impact

**New**:
- `backend/alembic/versions/0003_llm_calls.py`
- `backend/alembic/versions/0004_signals.py`
- `backend/src/analysis/__init__.py`
- `backend/src/analysis/api.py` — `class AnalysisService(Protocol)`
- `backend/src/analysis/models.py` — `LLMCall`, `Signal`
- `backend/src/analysis/repo.py` — `record_llm_call`, `insert_signal`, `today_cost_usd`
- `backend/src/analysis/services.py`
- `backend/src/analysis/adapters/__init__.py`
- `backend/src/analysis/adapters/qwen.py`
- `backend/src/analysis/adapters/openai.py`
- `backend/src/analysis/schemas.py` — Pydantic models, clamp ranges, JSON schema for OpenAI structured output
- `backend/tests/unit/test_clamp.py`
- `backend/tests/unit/test_trade_signal_schema.py`
- `backend/tests/unit/test_cost_cap.py`
- `backend/tests/integration/test_analysis_pipeline.py`
- `backend/tests/.cassettes/openai_signal.yaml`
- `backend/tests/.cassettes/openai_none.yaml`
- `backend/tests/.cassettes/ollama_qwen_relevant.yaml`
- `backend/tests/.cassettes/ollama_qwen_irrelevant.yaml`
- `frontend/src/api/signals.ts`
- `frontend/src/pages/SignalsPage.tsx`
- `frontend/src/components/SignalsTable.tsx`
- `frontend/src/components/DirectionBadge.tsx`
- `frontend/src/components/ConfidenceBar.tsx`

**Modified**:
- `backend/src/orchestrator/services.py` — fan-out по news, вызов `analysis.score_and_analyze` per news, isolated per-news error handling
- `backend/src/dashboard/router.py` — добавить `GET /api/signals`
- `backend/src/dashboard/dtos.py` — добавить `SignalDTO`
- `docker-compose.yml` — добавить `ollama` сервис (volume для модели), `hedge1-web` depends_on ollama
- `frontend/src/App.tsx` — route для `/signals`
- `ops/.env.example` — `OPENAI_API_KEY`, `OLLAMA_URL`, `QWEN_MODEL`, `QWEN_RELEVANCE_THRESHOLD`, `DAILY_LLM_BUDGET_USD`
- `README.md` — добавить шаг про `ollama pull qwen2.5:3b-instruct` (или auto-pull через entrypoint script)

**Test boundary**:
- Unit: clamp logic, schema validation, today_cost_usd aggregation
- Integration: wrap around `analysis.score_and_analyze` с VCR для обоих LLM'ов; full orchestrator chain (news → analysis → signals) с testcontainers
- VCR cassettes покрывают: Qwen relevant/irrelevant, OpenAI signal/NONE, OpenAI rate-limit error

## Acceptance

- [ ] `docker compose up -d` поднимает ollama (с persistent volume для модели)
- [ ] `docker compose exec ollama ollama pull qwen2.5:3b-instruct` (или автоматический pull) успешен
- [ ] Все 4 миграции применяются и откатываются без ошибок
- [ ] `docker compose run --rm hedge1-cli hourly-chain` после Issue 2's news ingestion: создаются `llm_calls` rows (Qwen + опционально GPT), 0..N signals rows
- [ ] Если хотя бы одна news прошла Qwen threshold (0.6) И GPT вернул direction != NONE → есть signal row
- [ ] Out-of-range LLM значения clamp'ятся (тест с VCR cassette, где OpenAI возвращает `take_profit_pct=99`) → клампится до 10.0, WARN в логах
- [ ] Cost cap: после `DAILY_LLM_BUDGET_USD` исчерпан → следующий GPT call пропускается, `llm_calls` row с `decision='budget_exceeded'`
- [ ] Qwen down: pipeline тихо, `llm_calls` rows с `decision='qwen_down_fail_closed'`, никаких GPT вызовов
- [ ] `curl http://localhost:8000/api/signals?limit=50` возвращает JSON
- [ ] Браузер `http://localhost:8000/signals` показывает SignalsPage с цветными badges и reasoning
- [ ] Coverage по `backend/src/analysis/` >= 80%
- [ ] `mypy --strict`, `ruff`, frontend `tsc`+`lint` — чисто
- [ ] No new `any` / `# type: ignore` без обоснования

## Out of Scope (для этого slice)

- `risk/` модуль, `trade_intents`, `trades`, `execution.execute` (Issue 4)
- `portfolio.sync_from_broker` (Issue 4)
- Qdrant similarity, OHLC market context для GPT prompt'а (slice #3, #4)
- LLM fallback chain Claude (slice #9)
- Streaming GPT responses, real-time WS push сигналов во frontend — только polling 30s
- Reasoning multi-line rendering, syntax highlight в UI — plain text expandable достаточно
