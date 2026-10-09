# [review:need-review] claude-accounts
# summary: `hedge1-cli claude-check` — one real `claude -p` round trip per account of the
#          ladder (claude-1..N); exit 1 on a dead login or when every account is limited.
"""hedge1-cli claude-check — prove every Claude account of the ladder answers."""

from __future__ import annotations

import asyncio

import typer

from src.analysis.api import probe_claude_accounts
from src.shared.config import get_settings
from src.shared.logging import configure_logging

# The cheapest tier: the check proves the login, not the model.
_PROBE_MODEL = "haiku"

app = typer.Typer(
    help="Round-trip one tiny call on every Claude account (CLAUDE_OAUTH_TOKENS / dirs).",
    invoke_without_command=True,
)


@app.callback()
def claude_check() -> None:
    configure_logging()
    settings = get_settings()
    results = asyncio.run(probe_claude_accounts(settings.claude_cli_binary, _PROBE_MODEL))
    marks = {"ok": "✓", "limited": "~", "failed": "✗"}
    for name, result in results:
        typer.echo(f"  {marks[result]} {name}: {result}")
    if any(result == "failed" for _, result in results):
        typer.echo("  a failed account is not logged in — re-run `claude setup-token` for it")
        raise typer.Exit(code=1)
    if all(result == "limited" for _, result in results):
        typer.echo("  every account is in its usage limit — the pipeline will fail closed")
        raise typer.Exit(code=1)
