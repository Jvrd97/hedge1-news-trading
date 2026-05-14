from __future__ import annotations

import asyncio

import typer

from src.orchestrator.services import run_hourly_chain
from src.shared.logging import configure_logging

app = typer.Typer(help="Run one hourly-chain cycle (news ingestion).", invoke_without_command=True)


@app.callback()
def hourly_chain() -> None:
    configure_logging()
    asyncio.run(_run())


async def _run() -> None:
    await run_hourly_chain()
