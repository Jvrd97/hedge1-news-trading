# [review:need-review] apikeys-01
# summary: /api/health/llm reports the key the pipeline will actually use —
# the stored one when set, the env one otherwise.
"""FastAPI router for the health endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import get_openai_models
from src.health.api import HealthStatus
from src.health.services import HealthServiceImpl
from src.settings.credentials import get_resolved_settings
from src.shared.config import Settings, reveal
from src.shared.db.session import get_session

router = APIRouter(tags=["health"])


class OpenAIConfig(BaseModel):
    filter_model: str
    classifier_model: str
    synthesizer_model: str
    daily_budget_usd: float
    relevance_threshold: float
    key_present: bool


class LlmHealth(BaseModel):
    """Status of LLM dependencies. OpenAI is the only provider since the
    Qwen/Ollama tier was removed — `openai` is set by env-var presence."""

    openai: str  # "configured" | "missing"
    openai_config: OpenAIConfig


@router.get("/health", response_model=HealthStatus)
async def get_health(session: AsyncSession = Depends(get_session)) -> HealthStatus:
    service = HealthServiceImpl(session)
    return await service.check()


@router.get("/health/llm", response_model=LlmHealth)
async def get_llm_health(
    settings: Settings = Depends(get_resolved_settings),
) -> LlmHealth:
    """Report whether an OpenAI key is configured. Does NOT call OpenAI.

    Resolved rather than raw env: a key entered in Settings is the one the next
    tick will use, and a health page that answered "missing" for it would be
    reporting on a deployment nobody is running.
    """
    key_present = bool(reveal(settings.openai_api_key))
    openai_status = "configured" if key_present else "missing"
    openai_models = get_openai_models()
    return LlmHealth(
        openai=openai_status,
        openai_config=OpenAIConfig(
            filter_model=openai_models.filter,
            classifier_model=openai_models.classifier,
            synthesizer_model=openai_models.synthesizer,
            daily_budget_usd=settings.daily_llm_budget_usd,
            relevance_threshold=settings.filter_relevance_threshold,
            key_present=key_present,
        ),
    )
