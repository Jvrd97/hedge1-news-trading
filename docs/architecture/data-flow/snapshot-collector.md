# Flow: Signal Snapshot Collector

> Per-signal forward price snapshots at horizons `[1h, 4h, 1d, 3d, 7d]`.
> Triggered by system cron — independent of the hourly chain.
> Modules involved: `performance/`, `analysis/`, `market/`.

This is the flow that builds the **dataset** — the actual product of v1.

## Pre-conditions

- A `signals` row exists with `created_at = T`.
- For horizon `h`, current wall-clock time is `>= T + h`.
- Capital.com REST is reachable (we read the price from `market/`, which is backed by Capital.com cache).

## The job

The CLI command `snapshot-collector` is invoked frequently (every 15 min is enough; the SQL is cheap). Each invocation:

1. Asks `performance/` to find all `(signal_id, horizon)` pairs whose `T + horizon <= now()` and that don't yet have a row in `signal_outcomes`.
2. For each, calls `market.get_price_at(asset, T + horizon)` to read the closest OHLC bar.
3. Inserts one `signal_outcomes` row per pair.

## Diagram

```mermaid
sequenceDiagram
    autonumber
    participant Cron as System cron (every 15 min)
    participant CLI as Typer CLI
    participant Perf as performance
    participant PG as PostgreSQL
    participant Mkt as market
    participant Cap as Capital.com REST

    Cron->>CLI: snapshot-collector
    CLI->>Perf: collect_due_snapshots()

    Perf->>PG: SELECT s.id, s.asset, s.created_at, h FROM signals s CROSS JOIN unnest(ARRAY['1h','4h','1d','3d','7d']) h WHERE NOT EXISTS (SELECT 1 FROM signal_outcomes o WHERE o.signal_id=s.id AND o.horizon=h) AND s.created_at + h::interval <= now()
    PG-->>Perf: list of due (signal_id, horizon)

    loop for each due pair
        Perf->>Mkt: get_price_at(asset, target_ts = signal.created_at + horizon)
        Mkt->>PG: SELECT * FROM ohlc_cache WHERE asset = ? AND date = target_date
        alt cache hit
            PG-->>Mkt: OHLCBar
        else cache miss (older bar not yet cached)
            Mkt->>Cap: GET /market_data?asset&date
            Cap-->>Mkt: OHLCBar
            Mkt->>PG: INSERT ohlc_cache
        end
        Mkt-->>Perf: price (close, or current bar mid for 1h/4h horizons)
        Perf->>Perf: pct_change = (price - signal.entry_reference_price) / signal.entry_reference_price
        Perf->>PG: INSERT signal_outcomes (signal_id, horizon, price_at_horizon, pct_change) — UNIQUE(signal_id, horizon)
    end

    Perf-->>CLI: {snapshots_written: N}
    CLI-->>Cron: exit 0
```

## Idempotency

- `signal_outcomes` has `UNIQUE(signal_id, horizon)`. Re-running a horizon for a signal is a no-op (insert-on-conflict-do-nothing).
- The work-discovery query naturally re-tries any pair whose previous insert raised — they reappear in the next sweep.

## Failure modes

### Capital.com REST down

- `market.get_price_at` raises.
- The current pair's snapshot is **skipped**, logged to `errors`. Other pairs proceed.
- Next sweep will re-discover it as `due` and try again.

### OHLC bar not yet available (e.g. weekend, market closed)

- For instruments that are closed on weekends (SPY, QQQ, JETS, XLE), the snapshot for a horizon that lands on weekend will read the next available trading bar — `market/` defines this resolution behavior.
- This is a **dataset semantics decision**: snapshot at `T + 1d` for a Friday signal really lands on Monday close. Recorded in the `target_ts` field on `signal_outcomes` so the analysis can decide whether to filter weekends.

### Signal entry_reference_price missing

- Older signals (before this field was added, or for assets that had no current bar at signal time) get `pct_change = NULL`. The raw `price_at_horizon` is still recorded.

### Massive backlog (e.g. system was down for a week)

- The discovery query returns thousands of due pairs. `Perf.collect_due_snapshots()` processes them in batches of 100 with `asyncio.gather` bounded by a semaphore, to avoid hammering the broker.

## Why this is a separate cron, not part of the hourly chain

- Different cadence. Hourly chain runs every hour; snapshots are checked more frequently (15 min) so 1h snapshots are not delayed by up to an hour.
- Different failure isolation. Snapshot failures should not block trading; trading failures should not block dataset accumulation.
- Different write pattern. Snapshot writes are bulk and idempotent; trading writes are one-at-a-time with strict ordering.
