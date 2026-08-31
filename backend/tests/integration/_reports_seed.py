# [review:need-review] selfreview-02
# summary: raw-SQL row seeding shared by the reports metrics/services/API tests.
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


async def truncate_report_tables(conn: AsyncConnection) -> None:
    """Empty every table the funnel counts, so a period is exactly what we seed."""
    for table in _TABLES_IN_DELETE_ORDER:
        await conn.execute(text(f"DELETE FROM {table}"))


async def insert_run(conn: AsyncConnection, *, started_at: datetime) -> int:
    result = await conn.execute(
        text(
            "INSERT INTO orchestrator_runs (started_at, status)"
            " VALUES (:started_at, 'completed') RETURNING id"
        ),
        {"started_at": started_at},
    )
    return int(result.scalar_one())


async def insert_news(conn: AsyncConnection, *, key: str, fetched_at: datetime) -> int:
    """One article. `key` only has to be unique — it fills both hash columns."""
    digest = key.ljust(64, "0")[:64]
    result = await conn.execute(
        text(
            "INSERT INTO news"
            " (uuid_from_elements, url_hash, url, title, snippet, source,"
            "  published_at, fetched_at)"
            " VALUES (:h, :h, :url, :title, '', 'reuters', :fetched_at, :fetched_at)"
            " RETURNING id"
        ),
        {
            "h": digest,
            "url": f"https://example.com/{key}",
            "title": f"headline {key}",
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
) -> int:
    """Stage-1 verdict. `asset=None` is the classifier saying "nothing tradeable"."""
    result = await conn.execute(
        text(
            "INSERT INTO news_classifications"
            " (news_id, asset, direction, confidence, model, raw_response,"
            "  latency_ms, cost_usd, created_at)"
            " VALUES (:news_id, :asset, NULL, NULL, 'gpt-4o-mini', '{}'::jsonb,"
            "  10, 0, :created_at) RETURNING id"
        ),
        {"news_id": news_id, "asset": asset, "created_at": created_at},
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
            "  'consilium', CAST(:raw_response AS jsonb), 10, 0, false, :created_at)"
            " RETURNING id"
        ),
        {
            "tick_id": tick_id,
            "asset": asset,
            "signal_id": signal_id,
            "direction": direction,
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
) -> None:
    await conn.execute(
        text(
            "INSERT INTO consilium_verdicts"
            " (synthesis_id, agent, direction, confidence, rationale, has_veto)"
            " VALUES (:synthesis_id, :agent, NULL, NULL, NULL, :has_veto)"
        ),
        {"synthesis_id": synthesis_id, "agent": agent, "has_veto": has_veto},
    )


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
) -> int:
    """One execution attempt.

    `closed_at` matters beyond bookkeeping: the `trades_active_per_asset`
    partial unique index allows only one open non-terminal trade per asset, so
    a second CONFIRMED row on the same asset has to be closed.
    """
    result = await conn.execute(
        text(
            "INSERT INTO trades"
            " (intent_id, asset, direction, size, entry_price_estimate,"
            "  take_profit_price, stop_loss_price, status, closed_at, created_at)"
            " VALUES (:intent_id, :asset, 'BUY', 1, 100, 110, 90, :status,"
            "  :closed_at, :created_at) RETURNING id"
        ),
        {
            "intent_id": intent_id,
            "asset": asset,
            "status": status,
            "closed_at": closed_at,
            "created_at": created_at,
        },
    )
    return int(result.scalar_one())
