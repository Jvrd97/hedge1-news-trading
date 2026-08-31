# [review:need-review] apikeys-01
# summary: the account sync logs in with resolved broker credentials.
"""hedge1-cli sync-account — open Capital.com session, persist one account snapshot."""

from __future__ import annotations

import asyncio

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from src.portfolio.api import portfolio_service_cm
from src.settings.credentials import resolved_settings
from src.shared.clients.capital_com import CapitalClient
from src.shared.db.session import get_engine
from src.shared.logging import configure_logging

app = typer.Typer(
    help="Sync the latest account snapshot from Capital.com.",
    invoke_without_command=True,
)


@app.callback()
def sync_account() -> None:
    configure_logging()
    asyncio.run(_run())


async def _run() -> None:
    settings = await resolved_settings()
    engine = get_engine()
    async with (
        CapitalClient.create(settings) as capital,
        AsyncSession(engine, expire_on_commit=False) as session,
        portfolio_service_cm(session, capital) as svc,
    ):
        snapshot = await svc.sync_from_broker()

    typer.echo(
        f"account_id={snapshot.account_id} currency={snapshot.currency} "
        f"balance={snapshot.balance} available={snapshot.available} "
        f"pnl={snapshot.profit_loss} equity={snapshot.equity} "
        f"synced_at={snapshot.synced_at.isoformat()}"
    )
