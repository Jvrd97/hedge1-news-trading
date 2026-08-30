# [review:need-review] run11-07-veto-calibration
# summary: hedge1-cli veto-stats — report how many signals the critic veto kills
# over the last N runs, at each candidate threshold.
"""hedge1-cli veto-stats — read-only calibration report for the critic veto.

Answers the question `CONSILIUM_VETO_THRESHOLD` was set without: of the
syntheses that reached a directional majority, how many did a critic NONE
cancel — and how that count moves if the threshold moves.
"""

from __future__ import annotations

import asyncio

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis import repo
from src.analysis.consilium import CRITIC_AGENT, Verdict
from src.analysis.consilium.veto_stats import format_report, summarize_veto
from src.shared.config import get_settings
from src.shared.db.session import get_engine
from src.shared.logging import configure_logging

_DEFAULT_RUNS = 20

app = typer.Typer(
    help="Report how many majorities the critic veto cancels, per threshold.",
    invoke_without_command=True,
)


@app.callback()
def veto_stats(
    runs: int = typer.Option(
        _DEFAULT_RUNS, "--runs", "-n", help="How many recent orchestrator runs to read."
    ),
) -> None:
    configure_logging()
    asyncio.run(_run(runs=runs))


async def _run(*, runs: int) -> None:
    settings = get_settings()
    engine = get_engine()
    try:
        async with AsyncSession(engine) as session:
            rows = await repo.fetch_verdicts_for_recent_runs(session, runs=runs)
    finally:
        await engine.dispose()

    groups = {
        synthesis_id: [
            Verdict(
                agent=row.agent,
                direction=row.direction,
                confidence=row.confidence,
                rationale=row.rationale,
                has_veto=row.has_veto,
            )
            for row in verdicts
        ]
        for synthesis_id, verdicts in rows.items()
    }
    stats = summarize_veto(groups, critic_agent=CRITIC_AGENT)

    typer.echo(f"runs={runs}")
    for line in format_report(
        stats, configured_threshold=settings.consilium_veto_threshold
    ):
        typer.echo(line)
