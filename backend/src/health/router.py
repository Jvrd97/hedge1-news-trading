# [review:need-review] claude-accounts
# summary: /api/health/llm reports the Claude CLI account ladder — which accounts exist,
# which are parked in a usage limit (as this process saw it), and the stage models.
"""FastAPI router for the health endpoint."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import claude_account_status, claude_cli_present
from src.health.api import HealthStatus
from src.health.services import HealthServiceImpl
from src.settings.credentials import get_resolved_settings
from src.shared.config import Settings
from src.shared.db.session import get_session

router = APIRouter(tags=["health"])


class ClaudeAccountDTO(BaseModel):
    name: str
    kind: str  # "token" | "config_dir" | "inherited"
    limited_until: datetime | None


class ClaudeConfig(BaseModel):
    filter_model: str
    narrator_model: str
    relevance_threshold: float
    binary_present: bool
    accounts: list[ClaudeAccountDTO]


class LlmHealth(BaseModel):
    """Status of the only LLM transport, the Claude CLI account ladder.

    `claude` is "ready" when the binary is present and at least one account is
    outside its limit, "limited" when every account is parked, "missing" when
    the binary is absent. Limits are as this web process saw them; the
    scheduler learns its own on its first refused call.
    """

    claude: str
    claude_config: ClaudeConfig


@router.get("/health", response_model=HealthStatus)
async def get_health(session: AsyncSession = Depends(get_session)) -> HealthStatus:
    service = HealthServiceImpl(session)
    return await service.check()


@router.get("/health/llm", response_model=LlmHealth)
async def get_llm_health(
    settings: Settings = Depends(get_resolved_settings),
) -> LlmHealth:
    """Report the Claude account ladder. Does NOT call the CLI."""
    present = claude_cli_present(settings.claude_cli_binary)
    accounts = [
        ClaudeAccountDTO(
            name=a.name,
            kind=a.kind,
            limited_until=(
                datetime.fromtimestamp(a.limited_until, tz=UTC)
                if a.limited_until is not None
                else None
            ),
        )
        for a in claude_account_status()
    ]
    if not present:
        status = "missing"
    elif all(a.limited_until is not None for a in accounts):
        status = "limited"
    else:
        status = "ready"
    return LlmHealth(
        claude=status,
        claude_config=ClaudeConfig(
            filter_model=settings.claude_filter_model,
            narrator_model=settings.report_narrator_model,
            relevance_threshold=settings.filter_relevance_threshold,
            binary_present=present,
            accounts=accounts,
        ),
    )
