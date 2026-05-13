# Flow: Hourly Chain

> The main pipeline. Triggered by system cron once per hour.
> Modules involved: `news/`, `analysis/`, `risk/`, `portfolio/`, `execution/`, `notifier/`, `orchestrator/`.

## Pre-conditions

- `hedge1-cli` container is up.
- PostgreSQL and Qdrant reachable.
- `.env` has Capital.com session creds, news API keys, Strong LLM key, Telegram bot token.
- Previous chain finished, OR previous chain hung (advisory lock will detect either).

## Happy path

```mermaid
sequenceDiagram
    autonumber
    participant Cron as System cron
    participant CLI as Typer CLI
    participant Orch as orchestrator
    participant PG as PostgreSQL
    participant News as news
    participant Anal as analysis
    participant Mkt as market
    participant Qwen as Qwen (Ollama)
    participant LLM as Strong LLM
    participant Risk as risk
    participant Port as portfolio
    participant Exec as execution
    participant Cap as Capital.com REST (via shared/clients/capital_com)
    participant Notif as notifier
    participant TG as Telegram

    Cron->>CLI: docker compose run hourly-chain
    CLI->>Orch: asyncio.run(run_hourly_chain())
    Orch->>PG: pg_try_advisory_lock(HOURLY_CHAIN_KEY)
    PG-->>Orch: acquired = true

    Orch->>News: fetch_recent()
    News->>News: per-source pull with watermark
    News->>News: dedupe (URL + semantic via Qdrant)
    News->>PG: INSERT new news rows
    News->>PG: UPDATE source_watermarks
    News-->>Orch: list[NewsItem] (e.g. 5 items)

    par per-news fan-out (Semaphore-bounded)
        Orch->>Anal: score_and_analyze(news_id)
        Anal->>Qwen: score(news, asset_universe)
        Qwen-->>Anal: {Asset: relevance_score}
        Anal->>PG: INSERT llm_calls (filter, cost=0)
        Note over Anal: For assets above threshold:
        Anal->>Mkt: get_recent_ohlc(asset, n=150)
        Mkt-->>Anal: list[OHLCBar]
        Anal->>News: find_similar(news_id, k=3)
        News-->>Anal: similar past NewsItems
        Anal->>LLM: POST signal generation
        LLM-->>Anal: StrongLLMSignal
        Anal->>PG: INSERT llm_calls (signal_gen, cost>0)
        Anal->>PG: INSERT signals (UNIQUE(news_id, asset))
        Anal-->>Orch: Signal | None

        alt Signal direction == NEUTRAL
            Orch->>Notif: notify(SignalGenerated, executed=false)
            Notif->>TG: push
        else direction in {UP, DOWN}
            Orch->>Port: sync_from_broker()
            Port->>Cap: GET /accounts/preferences (via shared/clients/capital_com)
            Cap-->>Port: account state
            Port->>PG: INSERT account_snapshots
            Port-->>Orch: AccountSnapshot

            Orch->>Risk: evaluate(signal)
            Risk->>Port: snapshot_account()
            Port-->>Risk: AccountSnapshot (equity, margin)
            Risk->>Exec: list_open_trades()
            Exec->>PG: SELECT trades WHERE status=FILLED AND closed_at IS NULL
            Exec-->>Risk: list[Trade] (current open positions)
            Risk->>Risk: sizing + SL/TP + conflict resolution
            Risk->>PG: INSERT trade_intents (PENDING)
            Risk-->>Orch: TradeIntent | None

            alt TradeIntent != None
                Orch->>Exec: execute(trade_intent)
                Exec->>PG: SELECT FOR UPDATE trade_intents WHERE id = ?
                Exec->>PG: UPDATE status = SENT
                Exec->>Cap: POST /positions (via shared/clients, client_request_id = intent.id)
                Cap-->>Exec: 2xx + deal_reference
                Exec->>PG: INSERT trades; UPDATE intent.status = CONFIRMED
                Exec-->>Orch: Trade
                Orch->>Notif: notify(SignalGenerated + TradeOpened)
                Notif->>TG: push
            else None (skip)
                Orch->>Notif: notify(SignalGenerated, skipped_reason)
                Notif->>TG: push
            end
        end
    end

    Orch->>PG: pg_advisory_unlock(HOURLY_CHAIN_KEY)
    Orch-->>CLI: done
    CLI-->>Cron: exit 0
```

## Failure modes

### Lock contention (previous run still in flight)

- `pg_try_advisory_lock` returns `false`.
- Orchestrator logs `hourly_chain.skipped reason=overlap` and exits 0.
- Cron will fire again at the next hour boundary.
- See [`../../adr/0011-per-step-transactions.md`](../../adr/0011-per-step-transactions.md).

### Strong LLM fails on news 2 of 5

- The `asyncio.gather` task for that news raises.
- The per-news error handler logs at `level=ERROR` and calls `notifier.alert(...)` with the context.
- Other 4 tasks proceed unaffected.
- Failed news is **not** retried in this tick; the news row remains in `news` for posterity (manual re-run with `cli reanalyze --news-id ...` is possible).

### Qwen unreachable

- `FilterChain` catches `TierUnavailableError` from `QwenTier`, falls through to `CheapRemoteTier` (e.g. `gpt-4o-mini`).
- Fallback call writes an `llm_calls` row with `cost_usd > 0` (counts toward cap).
- Telegram alert via `notifier.alert(...)`: `"Qwen down — running on remote LLM, cost ↑"`.
- See [`../../adr/0013-llm-filter-fallback-chain.md`](../../adr/0013-llm-filter-fallback-chain.md).

### Capital.com REST 5xx during order placement

- `OrderPlacer` retries 3× with exponential backoff (1s, 4s, 16s).
- On exhaustion: `trade_intents.status = FAILED`, JSON error log, `notifier.alert(...)`.
- **No late retry** in subsequent ticks — market has moved.
- See [`../../adr/0012-client-side-order-idempotency.md`](../../adr/0012-client-side-order-idempotency.md).

### Capital.com REST 5xx during `portfolio.sync_from_broker()` (pre-risk)

- `shared/clients/capital_com.CapitalComClient` retries 3× with exponential backoff (1s, 4s, 16s) on `GET /accounts/preferences`.
- On exhaustion: the orchestrator **aborts this per-news task** — risk is not evaluated for this signal. Stale `account_snapshots` is **not** acceptable input to sizing per [`../../adr/0005-capital-com-as-sot.md`](../../adr/0005-capital-com-as-sot.md).
- JSON error log + `notifier.alert(level="critical", module="portfolio", function="sync_from_broker", ...)`.
- The signal stays in the DB; the trader may manually re-trigger if appropriate. Other per-news tasks in the same chain proceed independently.
- See [`../../adr/0005-capital-com-as-sot.md`](../../adr/0005-capital-com-as-sot.md), [`../../adr/0020-portfolio-money-only.md`](../../adr/0020-portfolio-money-only.md).

### Capital.com 4xx `INSUFFICIENT_MARGIN`

- `trade_intents.status = REJECTED`. `notifier.alert(...)` tagged `risk_module_bug` because Risk should have caught this from `account_snapshots`.
- Manually fix Risk sizing logic; intent is terminal.

### LLM cost cap hit mid-tick

- `CostTracker.assert_under_cap()` raises `LLMBudgetExceededError`.
- `ChainRunner` catches at top level. Pending news fan-out tasks are cancelled. Already-completed signals stay.
- `notifier.alert(level="critical", module="analysis", ...)`: `"LLM daily cap $X reached — chain aborted"`.
- See [`../../adr/0015-llm-cost-cap.md`](../../adr/0015-llm-cost-cap.md).

### News fetch fails on one source (e.g. NewsAPI 429)

- That adapter's circuit breaker opens; other adapters proceed.
- `source_watermarks` is **not** advanced for the failed source — next tick retries.
- `notifier.alert(...)` if circuit stays open across multiple ticks.

### No news in the last hour

- `News.fetch_recent()` returns `[]`.
- Orchestrator logs `hourly_chain.no_news` and exits cleanly. No fan-out, no LLM cost.

## Latency budget (rough; to be measured)

| Step | Budget | Notes |
|---|---|---|
| Lock acquire | < 50 ms | local PG |
| News fetch (5 sources, parallel) | 2–10 s | network-bound |
| Qwen scoring (per news) | 0.5–3 s | local GPU |
| Strong LLM call (per signal) | 2–10 s | network-bound, the dominant cost |
| Risk evaluation | < 100 ms | pure logic |
| Capital.com order placement | 0.5–2 s | network-bound |
| Telegram push | < 500 ms | fire-and-forget acceptable |
| **Total per hourly tick (5 news, 3 signals)** | 30–60 s typical | Well under the 1-hour cron interval. |
