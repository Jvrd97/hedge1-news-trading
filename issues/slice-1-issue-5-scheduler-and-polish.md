# Scheduler container + ops polish — automatic hourly tick + E2E smoke + coverage gate

**Type**: AFK
**Blocked by**: [#slice-1-issue-4c-execution-and-trade-vertical]
**Estimated**: S (<2h)

Финальный vertical: третий entrypoint `hedge1-scheduler` запускает `run_hourly_chain` каждый час автоматически через `croniter + asyncio`. После этого `docker compose up -d` — single command для запуска всего production-ready stack'а. Плюс CI quality gates (coverage 70%, mypy strict, ruff) и E2E smoke script. Доказывает: ADR-0021 (in-process Python scheduler), `restart: unless-stopped`, replicas=1, что Postgres advisory lock защищает от concurrent ticks.

## Vertical Slice Layers

- [ ] **Schema**: нет изменений
- [ ] **Service**: `backend/src/scheduler/main.py` — `croniter("0 * * * *")` + `asyncio.sleep` loop, вызов `orchestrator.run_hourly_chain`, structured JSON логи через `python-json-logger`, exception в `run_hourly_chain` — caught + logged + continue
- [ ] **API**: ничего нового (scheduler вызывает существующий orchestrator)
- [ ] **UI**: ничего нового (frontend уже показывает результаты предыдущих slices)
- [ ] **Infra**: `docker-compose.yml` добавить service `hedge1-scheduler` (тот же image, command=`python -m scheduler.main`, `restart: unless-stopped`, `deploy.replicas=1`, depends_on postgres+ollama)
- [ ] **Infra**: `backend/Dockerfile` — убедиться что image знает все три CMD варианта (uvicorn, typer, scheduler)
- [ ] **Tests**: integration (scheduler module unit-testable: мокаем `run_hourly_chain`, прокручиваем time через `freezegun`, проверяем что croniter вычисляет правильный next tick); один integration test что два параллельных вызова `run_hourly_chain` приводят к одной реальной попытке (advisory lock)
- [ ] **Ops**: `scripts/e2e_smoke.py` — manual script: invoke `run_hourly_chain` против real Capital.com demo + real OpenAI + real Ollama, печатает summary (news count, llm_calls count, signal count, trade count, account balance delta)
- [ ] **CI gates**: `backend/pyproject.toml` — `[tool.pytest.ini_options]` с `addopts = "--cov-fail-under=70 --cov=src"`; `mypy --strict` и `ruff check` в pre-commit hook или CI workflow (если CI существует)
- [ ] **Docs**: финальный README polish — quickstart, environment setup, how to read logs, troubleshooting, smoke test invocation

## Module Map Impact

**New**:
- `backend/src/scheduler/__init__.py`
- `backend/src/scheduler/main.py`
- `backend/tests/unit/test_scheduler.py`
- `backend/tests/integration/test_advisory_lock.py`
- `scripts/e2e_smoke.py` (repo root or `ops/scripts/`)
- `.github/workflows/ci.yml` (optional — only if CI is wired in this issue; otherwise local-only gates)

**Modified**:
- `docker-compose.yml` — добавить `hedge1-scheduler` service
- `backend/Dockerfile` — гарантировать, что `python -m scheduler.main` запускается из image (entrypoint or CMD-override)
- `backend/pyproject.toml` — `croniter` dependency, pytest coverage gate config
- `README.md` — секция про автоматический tick'а scheduler'а, как читать `docker compose logs hedge1-scheduler`, как форсировать tick через `docker compose run hedge1-cli hourly-chain`

**Test boundary**:
- Unit: `scheduler.main` — мокаем `run_hourly_chain` и `datetime.now`, проверяем что cron expression правильный, что exception не убивает loop
- Integration: testcontainers-postgres, два конкурирующих вызова `run_hourly_chain` через `asyncio.gather` → ровно один реально выполняется (advisory lock), второй bails INFO log

## Acceptance

- [ ] `docker compose up -d --build` поднимает все 4 сервиса: `postgres`, `ollama`, `hedge1-web`, `hedge1-scheduler` — все `healthy` за 60s
- [ ] `docker compose logs hedge1-scheduler` показывает structured JSON лог "scheduler_started" с next tick timestamp
- [ ] В верх следующего часа (например в 14:00:00 ± 1s) scheduler автоматически вызывает `run_hourly_chain`, лог "tick_started" появляется
- [ ] После одного автоматического tick'а: ожидаемые DB rows (как в acceptance Issue 4) появляются без ручного вмешательства
- [ ] `docker compose restart hedge1-scheduler` — контейнер перезапускается, scheduler возобновляется (`restart: unless-stopped` работает)
- [ ] Если `docker compose stop hedge1-scheduler` во время tick'а (нечасто, но возможно) — никаких corrupt'а DB state'ов; partial trade с FSM в неудачном статусе log'ируется как ошибка, следующий tick его пропускает (через partial unique index)
- [ ] `python scripts/e2e_smoke.py` — печатает читаемый summary; не падает, если creds в .env заполнены
- [ ] `cd backend && uv run pytest --cov-fail-under=70` — все тесты зелёные, coverage >= 70% по `backend/src/` в целом
- [ ] `cd backend && uv run mypy --strict src/` — чисто на всём src/
- [ ] `cd backend && uv run ruff check src/ tests/` — чисто
- [ ] `cd frontend && pnpm tsc --noEmit && pnpm lint` — чисто
- [ ] README достаточен для нового человека: clone → fill .env → `docker compose up -d --build` → migrate → smoke test → видишь работающий dashboard
- [ ] No new `any` / `# type: ignore` без обоснования
- [ ] Финальная синхронизация: `docs/adr/0021-in-process-python-scheduler.md` и `docs/adr/0022-frontend-stack.md` оба `Status: Accepted`, без TODO'шек

## Out of Scope (для этого slice)

- Catch-up на missed tick (ADR-0021 явно skip-and-wait)
- Hot-reload schedule из env/DB — schedule в коде
- Multi-replica scheduler — replicas=1 hardcoded
- WebSocket trade-close events (slice #2)
- Notifier alerts на failed tick (slice #5)
- Production deploy automation, CI matrix, release pipeline — этот slice предполагает локальный single-host
- Prometheus/Grafana metrics — ADR-0016 logs-only достаточно для v1
