# News ingestion vertical — GDELT → `news` table → /api/news → NewsPage

**Type**: AFK
**Blocked by**: [#slice-1-issue-1-foundation]
**Estimated**: M (2-6h)

Тонкий vertical через `news/` модуль. CLI команда `hourly-chain` (минимальный orchestrator — только news fetch, никакой analysis) ингестит реальные новости из GDELT и показывает их в браузере. Доказывает: cron-style триггер → cross-module Protocol API (`orchestrator → news.fetch_recent`) → write через repo → read через dashboard → React tabular display.

## Vertical Slice Layers

- [ ] **Schema**: migration `0002_news.py` создаёт таблицу `news` с `url_hash CHAR(64) UNIQUE`, индексами на `published_at DESC` и `fetched_at DESC`
- [ ] **Service**: `news/services.py::fetch_recent()` через Protocol `NewsService` (`api.py`); `news/adapters/gdelt.py` — async httpx клиент к GDELT API
- [ ] **Service**: минимальный `orchestrator/services.py::run_hourly_chain()` — Postgres advisory lock + вызов `news.fetch_recent()`. Никакого analysis-chain'а пока.
- [ ] **API**: `GET /api/news?limit=50` через `dashboard/router.py` — возвращает последние news rows как `NewsDTO` (Pydantic)
- [ ] **API**: CLI команда `hedge1-cli hourly-chain` (Typer) — вызывает `run_hourly_chain()`
- [ ] **UI**: `frontend/src/pages/NewsPage.tsx` — TanStack Query polling `/api/news` каждые 30s, shadcn Table, колонки `published_at`, `source`, `title`, `snippet`
- [ ] **Tests**: unit (URL hash determinism, GDELT response parser), integration с testcontainers (`fetch_recent` через VCR cassette → `news` table → `GET /api/news` → правильный DTO; idempotency: запустить `hourly-chain` дважды → 0 дубликатов)

## Module Map Impact

**New**:
- `backend/alembic/versions/0002_news.py`
- `backend/src/news/__init__.py`
- `backend/src/news/api.py` — `class NewsService(Protocol): async def fetch_recent(self) -> list[News]`
- `backend/src/news/models.py` — `class News(Base)` с `Mapped[]`/`mapped_column()`
- `backend/src/news/repo.py` — `upsert_news_batch` с `ON CONFLICT (url_hash) DO NOTHING`
- `backend/src/news/services.py` — orchestrates GDELT adapter + repo
- `backend/src/news/adapters/__init__.py`, `backend/src/news/adapters/gdelt.py`
- `backend/src/orchestrator/__init__.py`, `backend/src/orchestrator/api.py`, `backend/src/orchestrator/services.py`
- `backend/src/dashboard/__init__.py` (если не создан в Issue 1), `backend/src/dashboard/dtos.py` (добавляем `NewsDTO`), endpoint `GET /api/news`
- `backend/src/cli/commands/hourly_chain.py` — Typer subcommand
- `backend/tests/unit/test_url_hash.py`
- `backend/tests/unit/test_gdelt_parser.py`
- `backend/tests/integration/test_news_pipeline.py`
- `backend/tests/.cassettes/gdelt_spy_response.yaml`
- `frontend/src/api/news.ts` — typed query hook
- `frontend/src/pages/NewsPage.tsx`
- `frontend/src/components/NewsTable.tsx`

**Modified**:
- `backend/src/web/main.py` — добавить include_router для dashboard news endpoint
- `backend/src/cli/main.py` — зарегистрировать `hourly_chain` subcommand
- `frontend/src/App.tsx` — роутинг для `/news`
- `ops/.env.example` — `GDELT_QUERY=("S&P 500" OR "SPY ETF")` (или оставить как hardcoded в adapter'е)

**Test boundary**:
- Unit: `news/adapters/gdelt.py::parse_response` без HTTP, чистая функция от raw JSON
- Integration: wrap around `orchestrator.run_hourly_chain` (smaller version без analysis chain'а) с testcontainers-postgres и VCR-replayed GDELT

## Acceptance

- [ ] `docker compose run --rm hedge1-cli alembic upgrade head` применяет миграцию `0002_news` без ошибок
- [ ] `docker compose run --rm hedge1-cli hourly-chain` завершается без exceptions, в логах structured JSON с количеством fetched/inserted news
- [ ] После одного `hourly-chain` запуска: `SELECT count(*) FROM news` >= 0 (зависит от GDELT response, может быть 0 в тихий час)
- [ ] Повторный `hourly-chain` сразу после первого: 0 дополнительных INSERT'ов (UNIQUE url_hash работает)
- [ ] `curl http://localhost:8000/api/news?limit=50` возвращает JSON-массив `NewsDTO`
- [ ] Браузер `http://localhost:8000/news` показывает таблицу новостей с auto-refresh 30s
- [ ] VCR cassette закоммичен в `backend/tests/.cassettes/`, CI зелёный offline
- [ ] Coverage по `backend/src/news/` >= 80%
- [ ] `mypy --strict`, `ruff`, frontend `tsc`+`lint` — чисто
- [ ] No new `any` / `# type: ignore` без обоснования

## Out of Scope (для этого slice)

- Qwen filter / GPT-4o calls (Issue 3)
- Signals, trade intents, trades таблицы и пайплайн (Issue 3 и 4)
- `source_watermarks` table — пока url_hash достаточно
- Multi-source: только GDELT (NewsAPI/Finnhub в slice #6)
- Real-time push в frontend — только polling
- Scheduler контейнер — пока запускаем `hedge1-cli` руками
