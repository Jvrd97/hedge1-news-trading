# Cross-cutting Concerns

> Concerns that affect 2+ modules. Single source of truth here.

## Authentication

- **No user auth in v1.** Single user, hardcoded.
- **Module-to-module trust is implicit** — all modules run in the same Python process and share the DB connection pool.
- **External API auth** is per-adapter:
  - Capital.com: API key + session token (POST `/session` to get a session, refresh as needed). See [`risks.md`](risks.md) for the spike checklist on session expiry.
  - News APIs: per-source API keys (GDELT is keyless).
  - Strong LLM (OpenAI / Anthropic): API key in `Authorization` header.
  - Telegram Bot: bot token in URL.
- **Dashboard exposure** — bound to `localhost` (or LAN behind home router). No public exposure in v1.

## Secrets

- All secrets in a `.env` file at repo root, loaded via `pydantic.BaseSettings`.
- `.env` is in `.gitignore`. **Never committed.**
- Backup is manual (the trader keeps a copy outside the repo).
- Per `.claude/CLAUDE.md`: agents are forbidden from modifying `.env`, `secrets/`, or `credentials.*`.

See [`../adr/0016-logs-only-observability.md`](../adr/0016-logs-only-observability.md) for why we don't run a vault in v1.

## Authorization

- **No internal authz** — single user, all modules trust each other.
- **External APIs enforce their own** rate limits and scopes; we treat them as untrusted boundaries (see "Failure modes" below).

## Observability

| Concern | Implementation in v1 | Deferred to v2 |
|---|---|---|
| Logs | Structured JSON via `loguru` (or `structlog`) → file (`logs/hedge1.jsonl`) + rotated daily; `correlation_id` propagated through the hourly chain via `contextvars` | Centralised log aggregation (Loki / OpenSearch) |
| Metrics | None — counters are reconstructed from logs / DB queries on the dashboard | Prometheus per-module |
| Traces | None | OpenTelemetry around LLM + broker calls |
| Error reporting | Errors are JSON log lines (`level=ERROR`). Critical errors trigger a direct, in-process `notifier.alert(level, module, function, exc, context)` call from the error site. **No `errors` table.** | Sentry (only if log+Telegram noise becomes painful); log shipper if a dashboard error view is needed |

See [`../adr/0016-logs-only-observability.md`](../adr/0016-logs-only-observability.md).

### Error reporting pattern

```python
# inside any module
try:
    await self._do_work(...)
except RecoverableError as exc:
    logger.error("module.work.failed", error_class=type(exc).__name__, error_message=str(exc))
    # graceful continuation — no alert
except CriticalError as exc:
    logger.error("module.work.failed", error_class=type(exc).__name__, error_message=str(exc))
    await self._notifier.alert(level="critical", module="<this module>", function="_do_work", exc=exc, context={...})
    raise
```

The call site decides what is "critical" — there is no central rule engine. `notifier/` accepts a stateless call, formats the Telegram message, and returns. No DB write.

### Logging conventions

- Every log line is a JSON object with: `ts`, `level`, `module`, `correlation_id`, `event`, plus event-specific fields.
- **Never log secrets, API keys, or full prompt bodies.** Token counts and model name are fine; full prompts are too long and may include news that's better fetched from the DB.
- LLM cost is logged at completion (`event="llm_call.completed"`, `cost_usd=...`) AND written to the `llm_calls` table.

## Async stack

The whole monolith is async-first. See [`../adr/0014-async-stack.md`](../adr/0014-async-stack.md).

| Concern | Library |
|---|---|
| Event loop | `asyncio` |
| HTTP client | `httpx.AsyncClient` |
| DB | `SQLAlchemy 2.0` async + `asyncpg` |
| Vector store | `qdrant-client` async API |
| Web | `FastAPI` + `uvicorn` |
| WebSocket client | `websockets` (or `httpx-ws`) inside FastAPI startup background task |
| CLI | `typer` (sync entrypoint that wraps `asyncio.run(main())`) |

**Per-news parallelism in the orchestrator** uses `asyncio.gather()` bounded by an `asyncio.Semaphore`. Per-adapter rate limits use a token-bucket implementation in `shared/ratelimit.py`.

## Failure mode policy

| Failure | Policy | ADR |
|---|---|---|
| Strong LLM fails on signal N of M | Continue with remaining signals; failed → JSON error log + `notifier.alert(...)`; **no in-tick retry** | [`0011`](../adr/0011-per-step-transactions.md) |
| Qwen unreachable | Fall back to a cheap remote LLM (e.g. `gpt-4o-mini`) for filtering; if both down, abort tick | [`0013`](../adr/0013-llm-filter-fallback-chain.md) |
| Capital.com REST down (placement) | Retry with exponential backoff (3 attempts), then `trade_intent.status = FAILED` + `notifier.alert(...)`; **no late retry** (market has moved) | [`0011`](../adr/0011-per-step-transactions.md), [`0012`](../adr/0012-client-side-order-idempotency.md) |
| Capital.com REST down (`portfolio.sync_from_broker()` during risk eval) | Retry 3× with exponential backoff (1s, 4s, 16s). On exhaustion: **abort this tick** (skip risk evaluation; orchestrator logs and exits the per-news task cleanly) + `notifier.alert(...)`. Stale `account_snapshots` is **not** an acceptable input to risk sizing per [`0005`](../adr/0005-capital-com-as-sot.md) | [`0005`](../adr/0005-capital-com-as-sot.md), [`0020`](../adr/0020-portfolio-money-only.md) |
| Capital.com WS disconnects | Auto-reconnect with backoff; on reconnect call `portfolio.sync_from_broker()` to recover the gap | [`0006`](../adr/0006-websocket-inside-fastapi.md) |
| Broker rejects order | Split by reason: `MARKET_CLOSED` → retry next tick; `INSUFFICIENT_MARGIN` / `INVALID_SIZE` → `FAILED` + `notifier.alert(...)` (Risk module bug) | [`0012`](../adr/0012-client-side-order-idempotency.md) |
| Hourly cron overlaps previous run | Postgres advisory lock at chain start; concurrent run exits immediately | [`0011`](../adr/0011-per-step-transactions.md) |
| Per-adapter rate limit (HTTP 429) | Honor `Retry-After`; per-adapter token bucket prevents most cases; circuit breaker on sustained 429 | [`0014`](../adr/0014-async-stack.md) |
| Daily/monthly LLM cost cap exceeded | Abort tick + `notifier.alert(...)` | [`0015`](../adr/0015-llm-cost-cap.md) |
| WS trade-close event duplicate / out-of-order (RA-2b) | Dedupe-on-receive in `web/ws_listener.py`: skip if matching `trades` row already has `closed_at IS NOT NULL`. On WS reconnect, sweep open `trades` against `GET /positions` to recover missed closes. RA-2b-safe regardless of broker semantics | [`0006`](../adr/0006-websocket-inside-fastapi.md) |

## Schema evolution

- **DB migrations**: Alembic, single `alembic/versions/`, naming `NNNN_<module>_<desc>.py`. See [`../adr/0017-single-alembic-chain.md`](../adr/0017-single-alembic-chain.md).
- **Module API contracts**: Protocol classes live in `src/<module>/api.py`. Breaking change = bump module's internal version + update all callers in same commit (everything is in one repo).
- **Config**: `pydantic.BaseSettings` validates `.env` on startup; missing / mistyped values fail loud.
- **No event schemas** — we use direct function calls, not events. See [`../adr/0004-direct-function-calls.md`](../adr/0004-direct-function-calls.md).

## PII / Compliance

- **No PII handled.** News is public; trading is single-user single-account.
- **Logging** redacts API keys and prompt bodies (per `.claude/CLAUDE.md`).
- **Data retention**: indefinite — the dataset IS the product. Disk usage is bounded by news volume and is small (text + small embeddings).

## Deployment

- **docker-compose** at repo root. Services:
  - `hedge1-web` (FastAPI on port 8000, exposed to `127.0.0.1` only)
  - `hedge1-cli` (idle by default; system cron does `docker compose run --rm hedge1-cli hourly-chain`)
  - `postgres` (Postgres 16, named volume)
  - `qdrant` (single collection)
  - `qwen` (Ollama or vLLM, GPU passthrough)
- **Cron** is a host-level cron, not in-container. See [`../adr/0010-two-entrypoints.md`](../adr/0010-two-entrypoints.md).
- **Backups**: weekly `pg_dump` to a known directory; manual.

## Code style (per `.claude/CLAUDE.md`)

- **Python**: type hints everywhere, `mypy --strict` clean, `ruff` for lint/format, `pytest` for tests, **`uv`** as package manager.
- Builtin generics: `list[X]`, `dict[K, V]`, `X | None`. Never `Optional[X]` or `List[X]`.
- DTOs (Pydantic) cross module boundaries — never return SQLAlchemy models from a service to another module.
- SQLAlchemy 2.0 `Mapped[]` / `mapped_column()`, never legacy `Column`.
- No `except: pass` without logging and an explicit reason.
- No magic numbers; named constants in `shared/constants.py`.
