# ADR-0010: Two entrypoints — FastAPI web (dashboard + WS) and Typer CLI (cron jobs)

- **Status**: Accepted (partially superseded by [`ADR-0021`](0021-in-process-python-scheduler.md) — the "no in-process scheduler" rule is relaxed; a third `hedge1-scheduler` entrypoint runs a pure-Python `croniter`+`asyncio` loop. Task queues / brokers remain forbidden.)
- **Date**: 2026-05-13

## Context

The monolith ([`0001-modular-monolith.md`](0001-modular-monolith.md)) has both interactive (dashboard) and batch (hourly chain, snapshot collector) workloads. It also needs a long-lived WebSocket consumer ([`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)). We need to choose how to package these as runnable processes.

## Options considered

1. **Two entrypoints**: FastAPI web (dashboard + WS background task) + Typer CLI (cron jobs).
2. **Three entrypoints**: same as above but a separate worker process for WS.
3. **One entrypoint**: FastAPI only, with `BackgroundTasks` / APScheduler driving the cron-style work in-process. No external cron.

## Decision

**Option 1: two entrypoints.**

- `hedge1-web` — FastAPI app on uvicorn. Serves dashboard read API and UI. Hosts the WebSocket listener as a startup background task.
- `hedge1-cli` — Typer commands. Specifically `hourly-chain`, `snapshot-collector`, and (future) `position-sync` if RA-2 falsifies. Cron lives on the host (system cron) and invokes `docker compose run --rm hedge1-cli <cmd>`.

Both processes share the same code image and the same DB; they differ only in the entrypoint command in docker-compose.

## Consequences

**Positive**:
- Job runs and dashboard runs can fail independently. A hung CLI invocation does not take down the dashboard.
- Cron is the host scheduler — well understood, easy to inspect, easy to tune. No in-process scheduling that adds another moving part.
- Clear mental model: `web` = always-on, `cli` = ephemeral.

**Negative**:
- Two service definitions in docker-compose to maintain.
- A WS event arriving during a `web` restart is lost; mitigated by sync-on-reconnect ([`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)).

## What this rules out

- ~~An in-process scheduler such as APScheduler. We deliberately delegate scheduling to the OS so the monolith itself is stateless about time.~~ **Updated by [`ADR-0021`](0021-in-process-python-scheduler.md)**: a third entrypoint `hedge1-scheduler` runs an in-process `croniter`+`asyncio` loop. APScheduler specifically is still ruled out; the allowed scheduler is a ~20-line pure-Python loop with no scheduler runtime dependency.
- A worker queue (Celery / RQ / arq / taskiq) with a broker like Redis. Overkill for a single-user hourly system. **Still forbidden under ADR-0021.**

## docker-compose sketch

```yaml
services:
  postgres: ...
  qdrant: ...
  qwen: ...   # Ollama or vLLM with GPU passthrough

  hedge1-web:
    image: hedge1:local
    command: uvicorn web.main:app --host 0.0.0.0 --port 8000
    ports:
      - "127.0.0.1:8000:8000"
    depends_on: [postgres, qdrant]

  hedge1-cli:
    image: hedge1:local
    command: ["sleep", "infinity"]   # idle; cron runs `docker compose run --rm hedge1-cli ...`
    depends_on: [postgres, qdrant, qwen]
```

Host crontab:

```
0 * * * * docker compose -f /opt/hedge1/docker-compose.yml run --rm hedge1-cli hourly-chain
*/15 * * * * docker compose -f /opt/hedge1/docker-compose.yml run --rm hedge1-cli snapshot-collector
```

## Related

- [`0001-modular-monolith.md`](0001-modular-monolith.md)
- [`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)
- [`0011-per-step-transactions.md`](0011-per-step-transactions.md)
