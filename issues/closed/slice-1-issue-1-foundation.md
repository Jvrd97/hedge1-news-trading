# Foundation — backend + frontend skeleton with end-to-end health check

**Type**: AFK
**Blocked by**: none
**Estimated**: M (2-6h)

Vertical скелет, прорезающий весь stack: Docker → Postgres → FastAPI → React → браузер. Без бизнес-логики, но **end-to-end результат**: открываешь localhost, видишь "healthy" из FastAPI отрендеренное в React. Доказывает что вся плумбинг держит до того, как мы заведём первый бизнес-модуль.

## Vertical Slice Layers

- [ ] **Schema**: Alembic init + одна no-op migration (создаём `_meta` table с одним row для smoke-проверки), reversible
- [ ] **Service**: stub `health/services.py` — возвращает `{"status": "ok", "db": "<select 1 result>"}`
- [ ] **API**: `GET /api/health` через `dashboard/router.py` (или временный `health/router.py`)
- [ ] **UI**: `frontend/src/pages/HealthPage.tsx` — TanStack Query fetch `/api/health`, рендерит badge dark-theme
- [ ] **Tests**: pytest skeleton зелёный (один smoke test проверяет migration + health endpoint через testcontainers), frontend `bun run typecheck && bun run lint` чисто

## Module Map Impact

**New**:
- `backend/pyproject.toml`, `backend/uv.lock`
- `backend/Dockerfile` — multi-stage, single image, CMD-vary
- `backend/alembic.ini`, `backend/alembic/env.py`, `backend/alembic/versions/0001_initial.py`
- `backend/src/shared/db/base.py`, `backend/src/shared/db/session.py`
- `backend/src/shared/logging.py` — structured JSON logger setup per ADR-0016
- `backend/src/health/services.py`, `backend/src/health/router.py`, `backend/src/health/api.py` (Protocol)
- `backend/src/web/main.py` — FastAPI app, mount routers, serve frontend `/dist`
- `backend/src/cli/main.py` — Typer app skeleton (just `--help` works)
- `backend/tests/conftest.py` — testcontainers-postgres fixture
- `backend/tests/integration/test_health.py`
- `frontend/package.json`, `frontend/bun.lock`, `frontend/tsconfig.json`, `frontend/build.ts`, `frontend/bunfig.toml`, `frontend/components.json`
- `frontend/styles/globals.css`, `frontend/src/index.css`
- `frontend/src/main.tsx`, `frontend/src/App.tsx`
- `frontend/src/api/client.ts`, `frontend/src/api/health.ts`
- `frontend/src/components/ui/` — shadcn init (Card, Badge components minimum)
- `frontend/src/pages/HealthPage.tsx`
- `frontend/Dockerfile` — build stage produces `/dist` mounted into hedge1-web
- `docker-compose.yml` (repo root) — `postgres`, `hedge1-web`
- `ops/.env.example`
- `README.md` (repo root) — minimal quickstart
- `docs/adr/0022-frontend-stack.md` — React+Vite+TS+TanStack Query+Tailwind+shadcn+dark theme

**Modified**: none (greenfield)

**Test boundary**: integration test wraps around `web.main:app` через `httpx.AsyncClient(transport=ASGITransport(app))`; Postgres от testcontainers; никаких внешних API в Issue 1

## Acceptance

- [ ] `docker compose up -d --build` поднимает `postgres` и `hedge1-web`, оба healthy за 60s
- [ ] `docker compose run --rm hedge1-cli alembic upgrade head` (используя тот же image c CMD-override) проходит без ошибок
- [ ] `curl http://localhost:8000/api/health` возвращает `{"status":"ok","db":"1"}`
- [ ] Браузер `http://localhost:8000` показывает HealthPage с зелёным badge "healthy" на dark background
- [ ] `cd backend && uv run pytest` — зелено (минимум 1 integration test)
- [ ] `cd backend && uv run mypy --strict src/` — чисто
- [ ] `cd backend && uv run ruff check src/ tests/` — чисто
- [ ] `cd frontend && bun run typecheck && bun run lint` — чисто
- [ ] `docs/adr/0022-frontend-stack.md` создан и согласован со стилем существующих ADR'ов
- [ ] README содержит 5-шаговый quickstart
- [ ] No new `any` / `# type: ignore` без обоснования в комментарии

## Out of Scope (для этого slice)

- News fetching, LLM calls, Capital.com integration, trades
- Scheduler container (`hedge1-scheduler`) — пока только web и cli
- Ollama в compose — добавляется в Issue 3
- Multi-page frontend — пока только HealthPage
- ADR-0021 — уже написан, ничего делать не нужно
