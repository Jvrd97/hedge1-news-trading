"""hedge1-cli backfill-prices — one-off: backfill daily OHLC history for every
tracked epic from Capital.com. Idempotent via `UNIQUE(epic, ts)`."""

from __future__ import annotations

import asyncio

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from src.prices.api import prices_service_cm
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import get_settings
from src.shared.db.session import get_engine
from src.shared.logging import configure_logging

app = typer.Typer(
    help="Backfill ~2 years of daily candles for the tracked epics.",
    invoke_without_command=True,
)


@app.callback()
def backfill_prices() -> None:
    configure_logging()
    asyncio.run(_run())


async def _run() -> None:
    settings = get_settings()
    engine = get_engine()
    async with (
        CapitalClient.create(settings) as capital,
        AsyncSession(engine, expire_on_commit=False) as session,
        prices_service_cm(session, capital) as svc,
    ):
        written = await svc.backfill()

    for epic, count in written.items():
        typer.echo(f"epic={epic} candles={count}")
