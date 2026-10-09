# [review:need-review] chat-memory
# summary: a compact, bounded text snapshot of the live system for the chat's
# system prompt, read only through other modules' api.py entry points.
"""The live state the chat model sees on every message.

Each section reads one other module through its `api.py` (ADR-0003) and is
capped by a named constant, so the snapshot stays the same size whatever the
tables hold. A section that fails is skipped with a warning — the session is
rolled back so the next section starts clean — and the chat answers with what
remains rather than not at all.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import get_instrument_labels, list_recent_analysis
from src.execution.api import list_recent_trades
from src.news.api import list_recent_news
from src.portfolio.api import latest_account_snapshot
from src.reports.api import latest_report

logger = logging.getLogger(__name__)

# How far back the trade list is scanned for still-open positions, and how
# many open and recent trades are shown.
TRADES_SCAN = 50
MAX_OPEN_TRADES = 10
MAX_RECENT_TRADES = 5
MAX_SIGNALS = 5
MAX_HEADLINES = 8
MAX_EPICS = 30

# One headline or label, the report narrative, and the whole snapshot.
MAX_LINE_CHARS = 160
MAX_REPORT_CHARS = 1_500
MAX_SNAPSHOT_CHARS = 8_000

# Trade statuses that mean the order reached, or is on its way to, the broker.
LIVE_TRADE_STATUSES = frozenset({"PENDING", "SENT", "CONFIRMED"})

Section = Callable[[AsyncSession], Awaitable[str]]


async def build_snapshot(session: AsyncSession) -> str:
    """Every section that could be read, joined and capped at `MAX_SNAPSHOT_CHARS`."""
    parts: list[str] = []
    for name, section in _SECTIONS:
        try:
            text = await section(session)
        except Exception:
            logger.warning("chat_snapshot_section_failed section=%s", name, exc_info=True)
            await session.rollback()
            continue
        if text:
            parts.append(f"### {name}\n{text}")
    return "\n\n".join(parts)[:MAX_SNAPSHOT_CHARS]


async def _account(session: AsyncSession) -> str:
    snap = await latest_account_snapshot(session)
    return (
        f"balance {snap.balance} {snap.currency}, equity {snap.equity}, "
        f"available {snap.available}, open P&L {snap.profit_loss} "
        f"(synced {snap.synced_at.isoformat()})"
    )


async def _trades(session: AsyncSession) -> str:
    trades = await list_recent_trades(session, limit=TRADES_SCAN)
    open_trades = [
        t for t in trades if t.closed_at is None and str(t.status) in LIVE_TRADE_STATUSES
    ][:MAX_OPEN_TRADES]
    lines = ["Open:"] + [
        f"- #{t.id} {t.asset} {t.direction} size {t.size} entry~{t.entry_price_estimate} "
        f"TP {t.take_profit_price} SL {t.stop_loss_price} [{t.status}] "
        f"since {t.created_at.isoformat()}"
        for t in open_trades
    ]
    if not open_trades:
        lines.append("- none")
    lines.append("Recent:")
    lines += [
        f"- #{t.id} {t.asset} {t.direction} [{t.status}] {t.created_at.isoformat()}"
        + (f" closed {t.closed_at.isoformat()} @ {t.closed_price}" if t.closed_at else "")
        for t in trades[:MAX_RECENT_TRADES]
    ] or ["- none"]
    return "\n".join(lines)


async def _report(session: AsyncSession) -> str:
    report = await latest_report(session)
    if report is None:
        return ""
    head = (
        f"{report.report_type} report {report.period_start.isoformat()} - "
        f"{report.period_end.isoformat()}"
    )
    body = (report.narrative or "(no narrative)")[:MAX_REPORT_CHARS]
    return f"{head}\n{body}"


async def _epics(session: AsyncSession) -> str:
    labels = list((await get_instrument_labels(session)).values())[:MAX_EPICS]
    return ", ".join(label[:MAX_LINE_CHARS] for label in labels)


async def _signals(session: AsyncSession) -> str:
    signals = await list_recent_analysis(session, limit=MAX_SIGNALS)
    return "\n".join(
        f"- {s.created_at.isoformat()} {s.asset} {s.direction} conf {s.confidence:.2f}: "
        f"{s.news_title[:MAX_LINE_CHARS]}"
        for s in signals
    )


async def _news(session: AsyncSession) -> str:
    news = await list_recent_news(session, limit=MAX_HEADLINES)
    return "\n".join(
        f"- {n.published_at.isoformat()} [{n.source}] {n.title[:MAX_LINE_CHARS]}" for n in news
    )


_SECTIONS: tuple[tuple[str, Section], ...] = (
    ("Account", _account),
    ("Trades", _trades),
    ("Latest report", _report),
    ("Tradeable instruments", _epics),
    ("Latest signals", _signals),
    ("Latest headlines", _news),
)
