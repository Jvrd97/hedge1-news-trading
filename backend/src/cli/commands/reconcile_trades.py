# [review:need-review] apikeys-01
# summary: the reconciler logs in with resolved broker credentials.
"""hedge1-cli reconcile-trades — sync broker-side trade closures into the DB.

Stateless: opens a Capital.com session, diffs our CONFIRMED-and-not-closed
trades against the broker's open positions, and records any closures with
their close price + timestamp from `/history/activity`. Intended to run on an
external cron (every 30-60s, ADR-0010).
"""

from __future__ import annotations

import asyncio

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from src.execution.api import reconcile_open_trades
from src.settings.credentials import resolved_settings
from src.shared.clients.capital_com import CapitalClient
from src.shared.db.session import get_engine
from src.shared.logging import configure_logging

app = typer.Typer(
    help="Reconcile broker-side trade closures into the DB.",
    invoke_without_command=True,
)


@app.callback()
def reconcile_trades() -> None:
    configure_logging()
    asyncio.run(_run())


async def _run() -> None:
    settings = await resolved_settings()
    engine = get_engine()
    async with (
        CapitalClient.create(settings) as capital,
        AsyncSession(engine, expire_on_commit=False) as session,
    ):
        result = await reconcile_open_trades(session, capital)

    typer.echo(
        f"checked={result.checked} closed={result.closed} "
        f"unresolved={result.unresolved}"
    )
