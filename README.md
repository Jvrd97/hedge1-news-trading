# hedge1

Autonomous demo-trading system: news → LLM analysis → Capital.com demo trades, with a React dashboard. Modular monolith, async Python 3.12, Postgres 16, Bun-built React frontend served by FastAPI.

Architecture lives in [`docs/architecture/`](docs/architecture/) and design decisions in [`docs/adr/`](docs/adr/). Slice #1 (this commit) is the **foundation**: end-to-end skeleton that proves Docker → Postgres → Alembic → FastAPI → React → browser before any business logic lands.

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
curl http://localhost:8000/api/health        # → {"status":"ok","db":"1"}
open  http://localhost:8000                  # browser → dark HealthPage with "healthy" badge
```

`docker compose ps` should show `postgres` and `hedge1-web` both `healthy` within ~60s of `up`.

## Development

### Backend

```bash
cd backend
uv sync                                       # creates .venv and installs deps
uv run pytest                                 # integration test via testcontainers-postgres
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

## Layout

```
backend/        Python 3.12 modular monolith (FastAPI + SQLAlchemy + Alembic)
  src/<module>/{api,services,models,...}.py per ADR-0002
  tests/{unit,integration}/                  testcontainers + VCR cassettes
  alembic/                                   single migration chain (ADR-0017)
frontend/       Bun + React 19 + Tailwind 4 + shadcn/ui (ADR-0022)
docs/
  adr/          architecture decision records
  architecture/ C4 container / component / data flow
ops/.env.example all configurable env vars, no secrets committed
docker-compose.yml postgres + hedge1-web (+ hedge1-cli profile for ad-hoc runs)
issues/         kanban issues; closed/ archive
```

## Project rules

The hard rules live in [`.claude/CLAUDE.md`](.claude/CLAUDE.md). Highlights:

- TDD for any business logic
- Module-first layout (ADR-0002); cross-module access only via Protocol API (ADR-0003)
- `mypy --strict`, `ruff`, `tsc`, `oxlint` are merge gates
- Structured JSON logs to stdout; no `errors` table (ADR-0016)
- Demo Capital.com only in v1 (ADR-0018)

## Trigger hourly chain manually

The full pipeline (news ingest → Qwen filter → GPT analysis → risk → demo execution)
runs as one CLI command — no scheduler needed for development:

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

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Capital.com credentials not configured` | `CAPITAL_COM_API_KEY` / `IDENTIFIER` / `PASSWORD` unset | Set all three in `.env`; demo keys must be generated while the Capital.com UI is in **demo** mode |
| `error.null.accountId` from Capital.com | API key generated against the wrong account mode | Regenerate the key in demo mode and update `.env` |
| `hedgingMode=ON detected` (409 on `/api/account/sync`) | The Capital.com account has hedging enabled | Disable hedging in the Capital.com UI, or set `ALLOW_HEDGING_MODE=true` |
| `Live trading requires both CAPITAL_COM_MODE=live AND LIVE_TRADING_CONFIRMED=true` | Only one of the two live-mode flags is set | v1 is demo-only — leave `CAPITAL_COM_MODE=demo` (ADR-0018) |
| Signals appear but no trades | Risk rejected every signal — check logs for `risk_skip_*` (wrong TP/SL side, min-distance, size below `min_deal_size`) | Adjust `MAX_POSITION_PCT`, or verify the LLM is emitting sane absolute prices |
| A trade is stuck `SENT` | `GET /confirms` did not resolve within the retry budget | Left for the slice #2 WebSocket reconcile; the position is real — check the Capital.com UI |

## Roadmap

See [`docs/roadmap-v1.md`](docs/roadmap-v1.md) and the open issues under [`issues/`](issues/). Slice #1 is the foundation; slices #2..#5 add news ingest, LLM analysis, demo execution, and the scheduler container respectively.
