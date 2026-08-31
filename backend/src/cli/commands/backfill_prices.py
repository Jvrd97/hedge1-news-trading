# [review:need-review] apikeys-01
# summary: the price backfill logs in with resolved broker credentials.
"""hedge1-cli backfill-prices — one-off: backfill OHLC history at the chosen
resolution for every tracked epic from Capital.com. Idempotent via
`UNIQUE(epic, ts, resolution)`."""

from __future__ import annotations

import asyncio

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from src.prices.api import prices_service_cm
from src.settings.credentials import resolved_settings
from src.shared.clients.capital_com import CapitalClient
from src.shared.db.session import get_engine
from src.shared.logging import configure_logging

app = typer.Typer(
    help="Backfill OHLC candles for the tracked epics at the given resolution.",
    invoke_without_command=True,
)


@app.callback()
def backfill_prices(
    resolution: str = typer.Option(
        "DAY", "--resolution", "-r", help="Capital.com resolution: DAY, HOUR, MINUTE, ..."
    ),
) -> None:
    configure_logging()
    asyncio.run(_run(resolution=resolution))


async def _run(*, resolution: str) -> None:
    settings = await resolved_settings()
    engine = get_engine()
    async with (
        CapitalClient.create(settings) as capital,
        AsyncSession(engine, expire_on_commit=False) as session,
        prices_service_cm(session, capital) as svc,
    ):
        written = await svc.backfill(resolution=resolution)

    for epic, count in written.items():
        typer.echo(f"epic={epic} resolution={resolution} candles={count}")
