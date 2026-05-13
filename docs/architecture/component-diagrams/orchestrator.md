# Component: `orchestrator/`

> C4 Level 3: internals of the hourly chain coordinator.
> See [`../container-diagram.md`](../container-diagram.md) for the module roster.
> See [`../data-flow/hourly-chain.md`](../data-flow/hourly-chain.md) for the sequence diagram of one tick.

## Responsibility

`orchestrator/` is a **thin coordinator**. It owns no tables. It calls other modules' service APIs in the right order, handles the per-news parallelism with `asyncio.gather` + a semaphore, and manages the chain-wide advisory lock.

It exists so business orchestration logic does not leak into the entrypoint layer (the CLI command is one line: `asyncio.run(orchestrator.run_hourly_chain())`).

## Diagram

```mermaid
C4Component
    title orchestrator/ — internal components

    Container_Boundary(orch, "orchestrator/") {
        Component(runner, "ChainRunner", "Acquires advisory lock, drives the chain, handles fan-out errors")
        Component(fanout, "PerNewsFanout", "asyncio.gather + Semaphore(N) for parallel per-news work")
        Component(error_sink, "ErrorSink", "Catches per-step failures, writes to errors table, triggers Telegram alert")
    }

    Component_Ext(news, "news/")
    Component_Ext(analysis, "analysis/")
    Component_Ext(risk, "risk/")
    Component_Ext(execution, "execution/")
    Component_Ext(notifier, "notifier/")
    ContainerDb_Ext(pg, "PostgreSQL", "advisory_lock + errors")

    Rel(runner, pg, "pg_try_advisory_lock(HOURLY_CHAIN_KEY) at start; release at end", "asyncpg")
    Rel(runner, news, "fetch_recent() -> list[News]", "Protocol")
    Rel(runner, fanout, "for news in fetched: schedule analyse+execute pipeline")
    Rel(fanout, analysis, "score_and_analyze(news_id) -> Signal | None", "Protocol")
    Rel(fanout, risk, "evaluate(signal) -> TradeIntent | None", "Protocol")
    Rel(fanout, execution, "execute(trade_intent) -> Trade | FailureReason", "Protocol")
    Rel(fanout, notifier, "notify(SignalGenerated, TradeExecuted, TradeRejected)", "Protocol")
    Rel(fanout, error_sink, "on exception in any step")
    Rel(error_sink, pg, "INSERT into errors")
    Rel(error_sink, notifier, "alert(error_summary)")
```

## Key code shape (illustrative)

```python
# src/orchestrator/services.py
class ChainRunner:
    async def run_hourly_chain(self) -> None:
        async with self._advisory_lock(HOURLY_CHAIN_KEY) as acquired:
            if not acquired:
                logger.info("hourly_chain.skipped", reason="overlap")
                return

            news_items = await self._news.fetch_recent()
            if not news_items:
                logger.info("hourly_chain.no_news")
                return

            sem = asyncio.Semaphore(self._max_parallel_llm)
            async with asyncio.TaskGroup() as tg:
                for n in news_items:
                    tg.create_task(self._process_one_with_sem(n, sem))
```

## Failure handling

- **Lock contention** → log + exit (no error). Next cron tick will try again.
- **Per-news exception** → caught by `ErrorSink`, written to `errors` table, Telegram alert fires. Other news continue ([`../../adr/0011-per-step-transactions.md`](../../adr/0011-per-step-transactions.md)).
- **Risk returns `None`** (skip / NEUTRAL signal) → no execution, no notification of trade — only signal notification.
- **Execution returns `FailureReason`** → log to `errors`, notify trader; no retry inside the tick ([`../../adr/0011-per-step-transactions.md`](../../adr/0011-per-step-transactions.md)).
- **LLM cost cap hit** → `analysis/` raises `LLMBudgetExceededError`; `ChainRunner` catches at top level, aborts remaining news, alerts.

## What `orchestrator/` does NOT do

- It does **not** know how news are fetched, scored, sized, or sent. It calls Protocols.
- It does **not** own state. Even the advisory lock is just a Postgres call.
- It does **not** drive the snapshot collector — that's a separate CLI command (`snapshot-collector`) calling `performance/` directly.
- It does **not** handle WebSocket events — those go directly through the FastAPI startup task in `src/web/ws_listener.py`.
