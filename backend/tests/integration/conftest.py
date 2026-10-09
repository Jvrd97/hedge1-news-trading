# [review:need-review] integ-tests-misc
# summary: integration fixtures — a guard that keeps every test off the real
# `claude` CLI, plus the reports slice's engine and opt-in table wipe.
"""Fixtures shared by the integration tests.

`_no_real_claude_cli` is autouse: every LLM stage spawns `claude -p` through
`src.analysis.adapters.claude_cli._spawn`, and on a developer machine that
binary is logged in to a real subscription. The guard makes the binary look
installed (so `analysis_service_cm` builds the service the same way on every
machine) and turns any spawn that a test did not script into a failed call,
which the adapters treat as fail-closed. A test that needs answers patches
`_spawn` itself; its monkeypatch runs after this one and wins.

The reports fixtures are opt-in. `clean_reports_db` deletes rows from the pipeline tables, so
it must never be autouse: the rest of the integration suite seeds those same
tables and would find them emptied underneath it.
"""

from __future__ import annotations

import shutil
from collections.abc import AsyncIterator, Mapping
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from src.analysis import api as analysis_api
from src.analysis.adapters import claude_cli

from tests.integration._reports_seed import truncate_report_tables

FAKE_CLAUDE_PATH = "/nonexistent/integration-tests/claude"
_CLAUDE_BINARY_NAME = "claude"
_REFUSED_RC = 1
_REFUSED_STDERR = "claude CLI is not available in the integration suite"


def _which(name: str, *args: object, **kwargs: object) -> str | None:
    if name.rsplit("/", 1)[-1] == _CLAUDE_BINARY_NAME:
        return FAKE_CLAUDE_PATH
    return shutil.which(name)


async def _refuse_spawn(
    argv: list[str], stdin: str, env: Mapping[str, str]
) -> tuple[int, str, str]:
    del argv, stdin, env
    return _REFUSED_RC, "", _REFUSED_STDERR


@pytest.fixture(autouse=True)
def _no_real_claude_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(analysis_api, "shutil", SimpleNamespace(which=_which))
    monkeypatch.setattr(claude_cli, "_spawn", _refuse_spawn)


@pytest_asyncio.fixture
async def reports_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def clean_reports_db(reports_engine: AsyncEngine) -> AsyncIterator[None]:
    """Empty the counted tables before and after, so a period holds only the seed."""
    async with reports_engine.begin() as conn:
        await truncate_report_tables(conn)
    yield
    async with reports_engine.begin() as conn:
        await truncate_report_tables(conn)
