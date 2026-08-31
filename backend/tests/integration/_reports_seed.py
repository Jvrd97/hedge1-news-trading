# [review:need-review] selfreview-04
# summary: raw-SQL row seeding shared by the reports metrics/services/API
# tests; gained run errors, consilium turns, verdict directions and closed /
# failed trades for the reliability, trading and seats groups.
"""Seed helpers for the reports tests.

Raw SQL on purpose: the metrics module is SQL, so the fixtures must not go
through the same ORM mappings the queries are being checked against. Every
helper takes an explicit timestamp — the whole point of the funnel is which
rows fall inside a period.

Not a `test_*` module, so pytest imports it without collecting it.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

# Tables the reports read, ordered so a DELETE never trips a foreign key.
_TABLES_IN_DELETE_ORDER = (
    "system_reports",
    "trades",
    "trade_intents",
    "consilium_verdicts",
    "consilium_turns",
    "llm_calls",
    "asset_synthesis",
    "signals",
    "news_classifications",
    "news",
    "orchestrator_runs",
)

# Latency every seeded row carries unless a test cares about the number.
DEFAULT_LATENCY_MS = 10


async def truncate_report_tables(conn: AsyncConnection) -> None:
    """Empty every table the funnel counts, so a period is exactly what we seed."""
    for table in _TABLES_IN_DELETE_ORDER:
        await conn.execute(text(f"DELETE FROM {table}"))


async def insert_run(
    conn: AsyncConnection,
    *,
    started_at: datetime,
    finished_at: datetime | None = None,
    status: str = "completed",
    error: str | None = None,
) -> int:
    """One orchestrator tick. `finished_at=None` is a run still in flight."""
    result = await conn.execute(
        text(
            "INSERT INTO orchestrator_runs (started_at, finished_at, status, error)"
            " VALUES (:started_at, :finished_at, :status, :error) RETURNING id"
        ),
        {
            "started_at": started_at,
            "finished_at": finished_at,
            "status": status,
            "error": error,
        },
    )
    return int(result.scalar_one())


async def insert_news(
    conn: AsyncConnection,
    *,
    key: str,
    fetched_at: datetime,
    source: str = "reuters",
    published_at: datetime | None = None,
    title: str | None = None,
) -> int:
    """One article. `key` only has to be unique — it fills both hash columns.

    `source` and `published_at` are what the duplicate detector groups on, so
    they are separate from `fetched_at`: eight retellings of one event arrive
    in the same fetch but carry their own publication times.
    """
    digest = key.ljust(64, "0")[:64]
    result = await conn.execute(
        text(
            "INSERT INTO news"
            " (uuid_from_elements, url_hash, url, title, snippet, source,"
            "  published_at, fetched_at)"
            " VALUES (:h, :h, :url, :title, '', :source, :published_at, :fetched_at)"
            " RETURNING id"
        ),
        {
            "h": digest,
            "url": f"https://example.com/{key}",
            "title": title or f"headline {key}",
            "source": source,
            "published_at": published_at or fetched_at,
            "fetched_at": fetched_at,
        },
    )
    return int(result.scalar_one())


async def insert_classification(
    conn: AsyncConnection,
    *,
    news_id: int,
    created_at: datetime,
    asset: str | None,
    direction: str | None = None,
    latency_ms: int = DEFAULT_LATENCY_MS,
    model: str = "gpt-4o-mini",
) -> int:
    """Stage-1 verdict. `asset=None` is the classifier saying "nothing tradeable"."""
    result = await conn.execute(
        text(
            "INSERT INTO news_classifications"
            " (news_id, asset, direction, confidence, model, raw_response,"
            "  latency_ms, cost_usd, created_at)"
            " VALUES (:news_id, :asset, :direction, NULL, :model, '{}'::jsonb,"
            "  :latency_ms, 0, :created_at) RETURNING id"
        ),
        {
            "news_id": news_id,
            "asset": asset,
            "direction": direction,
            "model": model,
            "latency_ms": latency_ms,
            "created_at": created_at,
        },
    )
    return int(result.scalar_one())


async def insert_llm_call(
    conn: AsyncConnection,
    *,
    news_id: int,
    created_at: datetime,
    decision: str,
    model: str = "gpt-4o-mini",
    cost_usd: str = "0",
    run_id: int | None = None,
    synthesis_id: int | None = None,
) -> int:
    """One row of the spend ledger.

    `decision` is what the pipeline stamped the call with — `classifier`,
    `consilium_turn`, `relevant`/`irrelevant` for the filter — and it is also
    the only link between a classification and the run it happened in.
    """
    result = await conn.execute(
        text(
            "INSERT INTO llm_calls"
            " (news_id, model, decision, cost_usd, created_at, run_id, synthesis_id)"
            " VALUES (:news_id, :model, :decision, CAST(:cost_usd AS numeric),"
            "  :created_at, :run_id, :synthesis_id) RETURNING id"
        ),
        {
            "news_id": news_id,
            "model": model,
            "decision": decision,
            "cost_usd": cost_usd,
            "created_at": created_at,
            "run_id": run_id,
            "synthesis_id": synthesis_id,
        },
    )
    return int(result.scalar_one())


async def insert_signal(
    conn: AsyncConnection,
    *,
    news_id: int,
    asset: str,
    created_at: datetime,
    direction: str = "BUY",
) -> int:
    result = await conn.execute(
        text(
            "INSERT INTO signals"
            " (news_id, asset, direction, confidence, entry_offset_pct,"
            "  take_profit_pct, stop_loss_pct, reasoning, clamped, created_at)"
            " VALUES (:news_id, :asset, :direction, 0.8, 0, 0, 0, 'seed', false,"
            "  :created_at) RETURNING id"
        ),
        {
            "news_id": news_id,
            "asset": asset,
            "direction": direction,
            "created_at": created_at,
        },
    )
    return int(result.scalar_one())


async def insert_synthesis(
    conn: AsyncConnection,
    *,
    tick_id: int,
    asset: str,
    created_at: datetime,
    decision: str | None,
    direction: str | None = None,
    signal_id: int | None = None,
    latency_ms: int = DEFAULT_LATENCY_MS,
    model: str = "consilium",
) -> int:
    """One `asset_synthesis` row.

    `decision` is the aggregator tag as the moderator records it, inside
    `raw_response`. `None` writes a payload without the key at all — what the
    single-agent synthesizer produces, and what the "unrecorded" bucket counts.
    """
    raw_response = (
        '{"direction": "NONE"}' if decision is None else f'{{"decision": "{decision}"}}'
    )
    result = await conn.execute(
        text(
            "INSERT INTO asset_synthesis"
            " (tick_id, asset, signal_id, direction, confidence, rationale, model,"
            "  raw_response, latency_ms, cost_usd, degraded, created_at)"
            " VALUES (:tick_id, :asset, :signal_id, :direction, NULL, NULL,"
            "  :model, CAST(:raw_response AS jsonb), :latency_ms, 0, false,"
            "  :created_at)"
            " RETURNING id"
        ),
        {
            "tick_id": tick_id,
            "asset": asset,
            "signal_id": signal_id,
            "direction": direction,
            "model": model,
            "latency_ms": latency_ms,
            "raw_response": raw_response,
            "created_at": created_at,
        },
    )
    return int(result.scalar_one())


async def insert_verdict(
    conn: AsyncConnection,
    *,
    synthesis_id: int,
    agent: str,
    has_veto: bool,
    direction: str | None = None,
    confidence: str | None = None,
) -> None:
    """One seat's final vote. `direction=None` is an abstention (NONE)."""
    await conn.execute(
        text(
            "INSERT INTO consilium_verdicts"
            " (synthesis_id, agent, direction, confidence, rationale, has_veto)"
            " VALUES (:synthesis_id, :agent, :direction,"
            "  CAST(:confidence AS numeric), NULL, :has_veto)"
        ),
        {
            "synthesis_id": synthesis_id,
            "agent": agent,
            "has_veto": has_veto,
            "direction": direction,
            "confidence": confidence,
        },
    )


async def insert_turn(
    conn: AsyncConnection,
    *,
    synthesis_id: int,
    turn_idx: int,
    agent: str,
    content: str,
    created_at: datetime,
    role: str = "assistant",
    model: str = "deepseek",
) -> int:
    """One line of the consilium transcript.

    `content` is what the seats metric reads to decide whether a seat argued a
    direction before its final vote, so tests write the protocol vocabulary
    (uppercase BUY / SELL) exactly as a seat would.
    """
    result = await conn.execute(
        text(
            "INSERT INTO consilium_turns"
            " (synthesis_id, turn_idx, agent, role, content, model, cost_usd,"
            "  created_at)"
            " VALUES (:synthesis_id, :turn_idx, :agent, :role, :content, :model, 0,"
            "  :created_at) RETURNING id"
        ),
        {
            "synthesis_id": synthesis_id,
            "turn_idx": turn_idx,
            "agent": agent,
            "role": role,
            "content": content,
            "model": model,
            "created_at": created_at,
        },
    )
    return int(result.scalar_one())


async def insert_intent(
    conn: AsyncConnection,
    *,
    signal_id: int,
    asset: str,
    created_at: datetime,
) -> int:
    result = await conn.execute(
        text(
            "INSERT INTO trade_intents"
            " (signal_id, asset, direction, size, take_profit_price, stop_loss_price,"
            "  entry_price_estimate, created_at)"
            " VALUES (:signal_id, :asset, 'BUY', 1, 110, 90, 100, :created_at)"
            " RETURNING id"
        ),
        {"signal_id": signal_id, "asset": asset, "created_at": created_at},
    )
    return int(result.scalar_one())


async def insert_trade(
    conn: AsyncConnection,
    *,
    intent_id: int,
    asset: str,
    created_at: datetime,
    status: str,
    closed_at: datetime | None = None,
    direction: str = "BUY",
    size: str = "1",
    entry_price_estimate: str = "100",
    take_profit_price: str = "110",
    stop_loss_price: str = "90",
    closed_price: str | None = None,
    failure_reason: str | None = None,
) -> int:
    """One execution attempt.

    `closed_at` matters beyond bookkeeping: the `trades_active_per_asset`
    partial unique index allows only one open non-terminal trade per asset, so
    a second CONFIRMED row on the same asset has to be closed.

    Prices arrive as strings and are cast in SQL: the columns are NUMERIC, and
    routing a price through a Python float is how a seeded 110 becomes
    109.99999999999999 and a take-profit exit stops looking like one.
    """
    result = await conn.execute(
        text(
            "INSERT INTO trades"
            " (intent_id, asset, direction, size, entry_price_estimate,"
            "  take_profit_price, stop_loss_price, status, closed_at,"
            "  closed_price, failure_reason, created_at)"
            " VALUES (:intent_id, :asset, :direction, CAST(:size AS numeric),"
            "  CAST(:entry AS numeric), CAST(:tp AS numeric), CAST(:sl AS numeric),"
            "  :status, :closed_at, CAST(:closed_price AS numeric),"
            "  :failure_reason, :created_at) RETURNING id"
        ),
        {
            "intent_id": intent_id,
            "asset": asset,
            "status": status,
            "closed_at": closed_at,
            "created_at": created_at,
            "direction": direction,
            "size": size,
            "entry": entry_price_estimate,
            "tp": take_profit_price,
            "sl": stop_loss_price,
            "closed_price": closed_price,
            "failure_reason": failure_reason,
        },
    )
    return int(result.scalar_one())
