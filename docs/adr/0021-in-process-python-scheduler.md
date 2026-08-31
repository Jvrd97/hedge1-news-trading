# ADR-0021: In-process Python scheduler (third entrypoint) — partially supersedes ADR-0010

- **Status**: Accepted, partially superseded by [`0025-job-schedules-in-db.md`](0025-job-schedules-in-db.md)
- **Date**: 2026-05-13
- **Supersedes (in part)**: [`0010-two-entrypoints.md`](0010-two-entrypoints.md)
- **Superseded (in part) by**: [`0025-job-schedules-in-db.md`](0025-job-schedules-in-db.md) (2026-08-31) — расписание переехало из константы `CRON_EXPR` в таблицу `job_schedules`. Заменены два пункта: «hardcoded cron expression in the module» в разделе Decision и запрет «Schedule configuration in env vars or DB» в разделе «What this rules out». Всё остальное — отдельный процесс, одна реплика, отсутствие очередей и брокеров, политика пропущенного тика — остаётся в силе.

## Context

[`ADR-0010`](0010-two-entrypoints.md) declared two entrypoints (`hedge1-web`, `hedge1-cli`) and explicitly ruled out an in-process scheduler ("such as APScheduler"). Scheduling was delegated to the host crontab invoking `docker compose run --rm hedge1-cli <cmd>`.

When we re-evaluated this during the v1 tracer-slice grilling, three friction points surfaced:

1. **Deploy ergonomics for a solo-dev / single-host project**. Host crontab is a separate deploy artifact, not version-controlled with the code. `docker compose up` does not start the chain; the operator must remember the `crontab -e` step.
2. **Cross-platform parity**. Host cron behaves differently on Linux/macOS/Windows. A containerized scheduler runs identically anywhere Docker runs.
3. **Visibility**. Cron stderr/stdout is host-side and easy to miss. A scheduler container streams structured JSON to `docker logs`, consistent with [`ADR-0016`](0016-logs-only-observability.md).

The original ADR-0010 concerns about in-process scheduling were:

- **Process crash = scheduler lost** (cron is recoverable by the OS).
- **Restart amplification** (process restart may miss a tick or fire immediately).
- **Time drift** (`asyncio.sleep(3600)` desyncs from wall clock over time).
- **Slippery slope** to task queues / brokers (Celery, RQ, arq).

These concerns are still valid. We do not dismiss them — we mitigate them and draw a sharp boundary about how far we go.

## Options considered

1. **Status quo (ADR-0010)**: external host cron, no in-process scheduling.
2. **Containerized external cron** (`supercronic` / `ofelia` in a Docker container): scheduling is still external to the Python process, just packaged with the stack. Closer to ADR-0010's spirit but adds a non-Python dependency.
3. **In-process Python scheduler as a third entrypoint** (`hedge1-scheduler`): a dedicated Python process running `croniter` + `asyncio`, invoking the same `orchestrator.run_hourly_chain` that `hedge1-cli hourly-chain` invokes.
4. **In-process scheduler inside `hedge1-web`**: register a background task at FastAPI startup. Same process serves API + WS + scheduling.

## Decision

**Option 3: in-process Python scheduler as a third entrypoint (`hedge1-scheduler`).**

- Same Docker image as `hedge1-web` and `hedge1-cli`. Third `CMD` variant only.
- Process: `python -m scheduler.main`.
- Implementation: ~20 lines using `croniter` + `asyncio`. No APScheduler, no task queue, no broker.
- Schedule: hardcoded cron expression in the module (`"0 * * * *"` for slice #1). Future schedules become additional named entries inside the same module, not external config.
- Replicas: **exactly 1**. Documented in `docker-compose.yml`. Postgres advisory lock in `orchestrator.run_hourly_chain` is the defense-in-depth if this is ever violated.
- Restart policy: `restart: unless-stopped` in compose.
- Missed-tick policy: **skip and wait for next tick**. We do not catch up. If the scheduler is down across a tick boundary, that tick is lost.

The CLI command `hedge1-cli hourly-chain` remains the unit-of-execution. The scheduler is a thin wrapper that calls the same orchestrator function. This preserves testability (manual trigger always works) and means the scheduler module owns *only* timing, not business logic.

## Consequences

**Positive**:
- `docker compose up -d` is sufficient to start a working system. No host-side configuration step.
- Identical behavior across Linux / macOS / Windows.
- Scheduler logs unified with the rest of the stack via `docker logs`, consistent with [`ADR-0016`](0016-logs-only-observability.md).
- Scheduling is version-controlled (cron expression lives in `backend/src/scheduler/main.py`, not in a host crontab file).
- Manual trigger (`docker compose run --rm hedge1-cli hourly-chain`) still works for dev / debug / smoke tests.

**Negative**:
- A third container in `docker-compose.yml` and a third CMD variant of the image.
- A crashed scheduler container is not restarted by the OS — it is restarted by Docker's `restart: unless-stopped` policy. This is functionally equivalent for a single-host deployment but is a different operational model than systemd-managed cron.
- Missed ticks during scheduler downtime are silently lost. Acceptable for an hourly cadence on a demo trading system; would need revisiting if SLA tightens.
- Scaling `hedge1-scheduler` to replicas > 1 would fire duplicate cron ticks. Mitigated by Postgres advisory lock, but explicitly documented as "do not scale".

## What this rules out (boundary preserved from ADR-0010)

- **Task queues** (Celery, RQ, arq, taskiq) — still forbidden. The scheduler invokes orchestrator code directly via `await`, not via a queued task.
- **External brokers** (Redis, RabbitMQ) as part of the scheduling pipeline — still forbidden.
- **APScheduler** as a dependency — still forbidden. We use `croniter` (pure Python time math, no scheduler runtime) + `asyncio` (stdlib).
- **In-process scheduler living inside `hedge1-web`** — explicitly rejected as Option 4. The web process must not own scheduling responsibilities.
- **Schedule configuration in env vars or DB** — the cron expression lives in code. Changes go through normal review and deploy.

The line we are drawing: **we allow a tiny pure-Python scheduling loop because it composes naturally with our async stack and keeps deploy a single `docker compose up`. We do not allow any infrastructure that requires a broker, state store, or external scheduler runtime.**

## Implementation sketch

`backend/src/scheduler/main.py`:

```python
import asyncio
import logging
from datetime import datetime
from croniter import croniter

from orchestrator.services import run_hourly_chain

logger = logging.getLogger(__name__)

CRON_EXPR = "0 * * * *"  # every hour at :00


async def main() -> None:
    cron = croniter(CRON_EXPR, datetime.now())
    while True:
        next_run = cron.get_next(datetime)
        sleep_for = (next_run - datetime.now()).total_seconds()
        if sleep_for > 0:
            await asyncio.sleep(sleep_for)
        try:
            await run_hourly_chain()
        except Exception:
            logger.exception("hourly_chain_failed")


if __name__ == "__main__":
    asyncio.run(main())
```

`docker-compose.yml` addition:

```yaml
hedge1-scheduler:
  image: hedge1:local
  command: python -m scheduler.main
  restart: unless-stopped
  depends_on: [postgres, ollama]
  deploy:
    replicas: 1
```

## Related

- [`0001-modular-monolith.md`](0001-modular-monolith.md)
- [`0010-two-entrypoints.md`](0010-two-entrypoints.md) — original two-entrypoint decision, partially superseded here
- [`0011-per-step-transactions.md`](0011-per-step-transactions.md)
- [`0016-logs-only-observability.md`](0016-logs-only-observability.md)
