# ADR-0014: Async stack throughout, parallel per-news with `asyncio.gather` + semaphore

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

The hourly chain is dominated by I/O: HTTP calls to news APIs, LLMs, the broker. The WebSocket listener ([`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)) is fundamentally async. Mixing sync and async in one process is painful (requires thread pools for blocking calls inside the async loop). The choice is async-everywhere or sync-everywhere; mixed is the worst option.

Within the chain, multiple news items can be analysed in parallel — each is independent. Sequential per-news `await` would waste wall-clock when LLM calls are 2–10 seconds each.

## Decision

**Async stack throughout. Parallel per-news fan-out via `asyncio.gather()` bounded by an `asyncio.Semaphore`.**

### Stack

| Concern | Library |
|---|---|
| Event loop | `asyncio` (standard library) |
| HTTP client | `httpx.AsyncClient` |
| DB | `SQLAlchemy 2.0` async + `asyncpg` driver |
| Vector store | `qdrant-client` async API |
| Web | `FastAPI` + `uvicorn` |
| WebSocket client | `websockets` (or `httpx-ws`) |
| CLI | `typer` (sync entrypoint, body wrapped in `asyncio.run(main())`) |

### Per-news parallelism pattern

```python
sem = asyncio.Semaphore(self._max_parallel_llm)  # config, default 3

async def process_one(news, sem):
    async with sem:
        signal = await analysis.score_and_analyze(news.id)
        if signal is None or signal.direction == "NEUTRAL":
            return await notifier.notify_signal(signal, executed=False)
        intent = await risk.evaluate(signal)
        if intent is None:
            return await notifier.notify_signal(signal, executed=False)
        result = await execution.execute(intent)
        await notifier.notify_signal(signal, executed=True, result=result)

async with asyncio.TaskGroup() as tg:
    for n in news_items:
        tg.create_task(process_one(n, sem))
```

`TaskGroup` (Python 3.11+) propagates exceptions cleanly; combined with the per-task try/except inside `process_one` (writes to `errors` table), one failed news does not cancel the others.

### Rate limiting

Per-adapter token bucket in `shared/ratelimit.py`. Each external client (news source, Qwen, strong LLM, Capital.com) has its own bucket sized to its provider's published limit. The semaphore above bounds concurrency; the buckets bound rate.

## Consequences

**Positive**:
- Wall-clock for the hourly tick stays bounded even with 5–10 news items because LLM calls run in parallel.
- Single event loop = one place to debug; no thread pool gymnastics.
- The same async machinery powers the WebSocket listener.

**Negative**:
- Every dev contributing must understand `async`. Not a problem at single-developer scale.
- Mistakes around "blocking call inside async function" are hard to spot. Mitigated by `mypy --strict` + `ruff` rules + `asyncio` debug mode in dev.

## What this rules out

- Sync-only libraries for any external I/O (no `requests`, no sync `psycopg2` in hot paths).
- Threading for parallelism. The GIL is fine when we're I/O-bound, and async is the better tool.
- Calling sync code from inside async without `asyncio.to_thread` (which we avoid anyway).

## Related

- [`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md)
- [`0011-per-step-transactions.md`](0011-per-step-transactions.md)
- [`0010-two-entrypoints.md`](0010-two-entrypoints.md)
- [`../architecture/component-diagrams/orchestrator.md`](../architecture/component-diagrams/orchestrator.md)
