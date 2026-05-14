"""Manual end-to-end smoke test — NOT run in CI.

Invokes `run_hourly_chain` once against the *real* dependencies (Capital.com
demo, OpenAI, Ollama) and prints a human-readable before/after summary: news,
llm_calls, signals and trades row counts, plus the demo account balance delta.

Safe to run: v1 is demo-only (ADR-0018). Idempotent — news is SHA-256 deduped,
signals carry a processed marker, the partial-unique index blocks a second open
trade per asset. With no Capital.com creds set, phases 2 and 3 are skipped and
only news ingestion runs.

Requires a populated environment (DATABASE_URL at minimum; Capital.com creds
and OPENAI_API_KEY for the full chain). Run it from the backend package so the
`src.*` imports resolve:

    cd backend && uv run python ../scripts/e2e_smoke.py

or inside the stack:

    docker compose run --rm --entrypoint python hedge1-cli ../scripts/e2e_smoke.py
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from src.orchestrator.services import run_hourly_chain
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import get_settings
from src.shared.db.session import get_engine
from src.shared.logging import configure_logging

_COUNT_TABLES = ("news", "llm_calls", "signals", "trades")


async def _row_counts(session: AsyncSession) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in _COUNT_TABLES:
        result = await session.execute(text(f"SELECT count(*) FROM {table}"))
        counts[table] = int(result.scalar_one())
    return counts


async def _account_balance() -> Decimal | None:
    """Demo account balance, or None when Capital.com creds are not configured."""
    settings = get_settings()
    if settings.capital_com_api_key is None:
        return None
    async with CapitalClient.create(settings) as client:
        account = await client.get_account()
        return account.balance


async def main() -> None:
    configure_logging()
    engine = get_engine()
    try:
        async with AsyncSession(engine) as session:
            before = await _row_counts(session)
        balance_before = await _account_balance()

        print("running run_hourly_chain against real dependencies ...\n")
        await run_hourly_chain()

        async with AsyncSession(engine) as session:
            after = await _row_counts(session)
        balance_after = await _account_balance()
    finally:
        await engine.dispose()

    print("=== e2e smoke summary ===")
    for table in _COUNT_TABLES:
        delta = after[table] - before[table]
        print(f"  {table:<10} {before[table]:>6} -> {after[table]:>6}  (+{delta})")
    if balance_before is not None and balance_after is not None:
        delta_balance = balance_after - balance_before
        print(
            f"  {'balance':<10} {balance_before:>6} -> {balance_after:>6}  "
            f"(delta {delta_balance})"
        )
    else:
        print(f"  {'balance':<10} n/a (no Capital.com creds configured)")


if __name__ == "__main__":
    asyncio.run(main())
