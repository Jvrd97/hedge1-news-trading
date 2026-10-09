# [review:need-review] claude-accounts
# summary: registered the veto-stats calibration and claude-check (account ladder) commands
"""hedge1-cli — Typer app, second of three entrypoints (ADR-0010 / ADR-0021).

Slice #1 ships only `--help`; business commands (`hourly-chain`, etc.)
land alongside their orchestrator in later issues.
"""

from __future__ import annotations

import typer

from src.cli.commands.backfill_prices import app as backfill_prices_app
from src.cli.commands.claude_check import app as claude_check_app
from src.cli.commands.hourly_chain import app as hourly_chain_app
from src.cli.commands.reconcile_trades import app as reconcile_trades_app
from src.cli.commands.sync_account import app as sync_account_app
from src.cli.commands.veto_stats import app as veto_stats_app
from src.shared.logging import configure_logging

app = typer.Typer(
    name="hedge1-cli",
    help="hedge1 command-line entrypoint.",
    no_args_is_help=True,
)


app.add_typer(hourly_chain_app, name="hourly-chain")
app.add_typer(sync_account_app, name="sync-account")
app.add_typer(backfill_prices_app, name="backfill-prices")
app.add_typer(reconcile_trades_app, name="reconcile-trades")
app.add_typer(veto_stats_app, name="veto-stats")
app.add_typer(claude_check_app, name="claude-check")


@app.callback()
def _bootstrap() -> None:
    configure_logging()


def main() -> None:
    app()


if __name__ == "__main__":
    main()
