# hedge1

Autonomous demo-trading system: news → LLM analysis → Capital.com demo trades, with a React dashboard. Modular monolith, async Python 3.14, Postgres 16, Bun-built React frontend served by FastAPI.

Architecture lives in [`docs/architecture/`](docs/architecture/) and design decisions in [`docs/adr/`](docs/adr/). Slice #1 is the **foundation-to-scheduler** vertical: news ingestion → Qwen filter → GPT analysis → risk → demo execution, driven automatically by an in-process hourly scheduler (ADR-0021).

## Quickstart (5 steps)

```bash
# 1. Clone (you already did)
cd hedge1

# 2. Configure env
cp ops/.env.example ops/.env       # adjust if you want non-default ports/passwords
ln -sf ops/.env .env               # docker compose auto-loads .env from repo root

# 3. Build images and start the stack
docker compose up -d --build

# 4. Apply database migrations (one-time, idempotent)
docker compose run --rm hedge1-cli alembic upgrade head

# 5. Smoke test
curl http://localhost:8555/api/health        # → {"status":"ok","db":"1"}
open  http://localhost:8555                  # browser → dark HealthPage with "healthy" badge
```

`docker compose up -d --build` starts all four services — `postgres`, `ollama`,
`hedge1-web`, `hedge1-scheduler` — and `docker compose ps` should show every one
`healthy` within ~60s. The scheduler then runs `run_hourly_chain` automatically
at the top of every hour (see [Scheduler](#scheduler) below).

## Development

### Backend

```bash
cd backend
uv sync                                       # creates .venv and installs deps
uv run pytest                                 # testcontainers-postgres; gated at 70% coverage
uv run mypy --strict src/
uv run ruff check src/ tests/
```

### Frontend

```bash
cd frontend
bun install
bun run dev                                   # http://localhost:3000, HMR
bun run typecheck
bun run lint
bun run build                                 # writes dist/
```

The production image (`backend/Dockerfile`) builds the frontend with Bun in a multi-stage build, then `COPY --from=frontend-build` brings `dist/` into the runtime image. FastAPI mounts that directory as `StaticFiles` at `/`, so a single container serves both `/api/*` and the SPA.

## Docker Env Vars

`docker compose --env-file backend/.env ...` and `environment:` in
`docker-compose.yml` solve two different problems.

`--env-file` is for **Compose-time substitution on the host**. It lets Compose
expand values like `${CURRENT_API_KEY}` while parsing `docker-compose.yml`.
That alone does **not** mean every variable from `backend/.env` is available
inside the container process.

The container only receives variables that are explicitly passed through one of
these mechanisms:

- `service.environment:` in `docker-compose.yml`
- `service.env_file:` in `docker-compose.yml`
- variables baked into the image itself

That is why a key can exist in `backend/.env` but still be missing at runtime in
Python. If the app reads `os.environ`, Pydantic `BaseSettings`, or similar
inside a container, the variable must be injected into that service's container
environment.

Example:

```yaml
hedge1-web:
  environment:
    CURRENT_API_KEY: ${CURRENT_API_KEY:-}
```

Use this rule of thumb:

- If a value is needed only while Compose is parsing YAML, `--env-file` is enough.
- If application code inside a container needs the value at runtime, add it to
  that service's `environment:` or `env_file:`.
- If multiple services use the same key, pass it to each of them explicitly.

In this project, `CURRENT_API_KEY` is needed by backend code running inside the
`hedge1-web` container, so it must be listed in that service's environment, not
only stored in `backend/.env`.

## Layout

```
backend/        Python 3.14 modular monolith (FastAPI + SQLAlchemy + Alembic)
  src/<module>/{api,services,models,...}.py per ADR-0002
  src/scheduler/main.py                      hedge1-scheduler entrypoint (ADR-0021)
  tests/{unit,integration}/                  testcontainers + VCR cassettes
  alembic/                                   single migration chain (ADR-0017)
frontend/       Bun + React 19 + Tailwind 4 + shadcn/ui (ADR-0022)
docs/
  adr/          architecture decision records
  architecture/ C4 container / component / data flow
ops/.env.example all configurable env vars, no secrets committed
scripts/e2e_smoke.py  manual end-to-end smoke test against real dependencies
docker-compose.yml postgres + ollama + hedge1-web + hedge1-scheduler
                   (+ hedge1-cli profile for ad-hoc runs)
issues/         kanban issues; closed/ archive
```

## Project rules

The hard rules live in [`.claude/CLAUDE.md`](.claude/CLAUDE.md). Highlights:

- TDD for any business logic
- Module-first layout (ADR-0002); cross-module access only via Protocol API (ADR-0003)
- `mypy --strict`, `ruff`, `tsc`, `oxlint` are merge gates
- Structured JSON logs to stdout; no `errors` table (ADR-0016)
- Demo Capital.com only in v1 (ADR-0018)

## Scheduler

`hedge1-scheduler` is the third entrypoint (ADR-0021): an in-process `croniter` +
`asyncio` loop that calls `run_hourly_chain` at the top of every hour. It is part
of `docker compose up` — no host crontab, no separate deploy step. The cron
expression lives in code (`backend/src/scheduler/main.py`), capped at one replica;
the Postgres advisory lock in `run_hourly_chain` is the defense-in-depth.

```bash
# Watch the scheduler — structured JSON: "scheduler_started", then "tick_started"
# / "tick_finished" at each :00.
docker compose logs -f hedge1-scheduler

# Restart is transparent — restart: unless-stopped resumes the loop. A missed
# tick during downtime is skipped, not caught up (ADR-0021).
docker compose restart hedge1-scheduler
```

## Trigger hourly chain manually

The same pipeline (news ingest → Qwen filter → GPT analysis → risk → demo
execution) is also a one-shot CLI command — use it to force a tick for dev,
debug, or smoke tests instead of waiting for the next hour:

```bash
docker compose run --rm hedge1-cli hourly-chain
```

This is safe to re-run: news is SHA-256 deduplicated, signals carry a `processed_at`
marker, and the `trades_active_per_asset` partial-unique index prevents a second
open trade on the same asset. With no Capital.com credentials set, Phases 2 and 3
are skipped (logged as `phase2_skipped_no_capital_creds` /
`phase3_skipped_no_capital_creds`) and only news ingestion runs.

The dashboard exposes the same trigger as a button on `#/signals`; results land on
`#/signals` (analysis) and `#/trades` (executions).

## Smoke test

`scripts/e2e_smoke.py` runs one `run_hourly_chain` against the *real* dependencies
(Capital.com demo, OpenAI, Ollama) and prints a before/after summary of news,
`llm_calls`, signal and trade row counts plus the demo account balance delta.
Requires a populated `.env`:

```bash
cd backend && uv run python ../scripts/e2e_smoke.py
```

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Capital.com credentials not configured` | `CAPITAL_COM_API_KEY` / `IDENTIFIER` / `PASSWORD` unset | Set all three in `.env`; demo keys must be generated while the Capital.com UI is in **demo** mode |
| `error.null.accountId` from Capital.com | API key generated against the wrong account mode | Regenerate the key in demo mode and update `.env` |
| `hedgingMode=ON detected` (409 on `/api/account/sync`) | The Capital.com account has hedging enabled | Disable hedging in the Capital.com UI, or set `ALLOW_HEDGING_MODE=true` |
| `Live trading requires both CAPITAL_COM_MODE=live AND LIVE_TRADING_CONFIRMED=true` | Only one of the two live-mode flags is set | v1 is demo-only — leave `CAPITAL_COM_MODE=demo` (ADR-0018) |
| Signals appear but no trades | Risk rejected every signal — check logs for `risk_skip_*` (wrong TP/SL side, min-distance, size below `min_deal_size`) | Adjust `MAX_POSITION_PCT`, or verify the LLM is emitting sane absolute prices |
| A trade is stuck `SENT` | `GET /confirms` did not resolve within the retry budget | Left for the slice #2 WebSocket reconcile; the position is real — check the Capital.com UI |
| `hedge1-scheduler` never ticks | Container not running, or you are mid-hour and the next `:00` has not arrived | `docker compose ps hedge1-scheduler`; check logs for `scheduler_started`; force a run with `docker compose run --rm hedge1-cli hourly-chain` |

## Roadmap

See [`docs/roadmap-v1.md`](docs/roadmap-v1.md) and the open issues under [`issues/`](issues/). Slice #1 is complete: foundation, news ingest, LLM analysis, demo execution, and the in-process scheduler container. Slice #2 adds WebSocket trade-close reconciliation.
