"""FastAPI router for the health endpoint."""

from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import get_openai_models
from src.health.api import HealthStatus
from src.health.services import HealthServiceImpl
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_session

router = APIRouter(tags=["health"])


class QwenConfig(BaseModel):
    model: str
    ollama_url: str
    relevance_threshold: float


class OpenAIConfig(BaseModel):
    filter_model: str
    classifier_model: str
    synthesizer_model: str
    daily_budget_usd: float
    key_present: bool


class LlmHealth(BaseModel):
    """Status of LLM dependencies. `ollama` checks reachability + model availability."""

    ollama: str  # "ok" | "down" | "model_missing"
    qwen_model: str | None
    openai: str  # "configured" | "missing"
    qwen_config: QwenConfig
    openai_config: OpenAIConfig


@router.get("/health", response_model=HealthStatus)
async def get_health(session: AsyncSession = Depends(get_session)) -> HealthStatus:
    service = HealthServiceImpl(session)
    return await service.check()


@router.get("/health/llm", response_model=LlmHealth)
async def get_llm_health(settings: Settings = Depends(get_settings)) -> LlmHealth:
    """Probe Ollama for the configured Qwen model + verify OpenAI key is set.

    Does NOT call OpenAI (would cost tokens). Just checks the env var is present.
    """
    qwen_status = "down"
    matched_model: str | None = None
    expected = settings.qwen_model
    try:
        async with httpx.AsyncClient(timeout=2.0) as http:
            response = await http.get(f"{settings.ollama_url}/api/tags")
        if response.status_code == 200:
            models = [m.get("name", "") for m in response.json().get("models", [])]
            # Ollama tag aliasing: `qwen2.5:3b` and `qwen2.5:3b-instruct` may
            # resolve to the same blob but the API still rejects the wrong tag.
            # Require exact-name match to keep this badge honest.
            matched_model = expected if expected in models else None
            qwen_status = "ok" if matched_model else "model_missing"
    except httpx.RequestError:
        qwen_status = "down"

    openai_status = "configured" if settings.openai_api_key else "missing"
    openai_models = get_openai_models()
    return LlmHealth(
        ollama=qwen_status,
        qwen_model=matched_model,
        openai=openai_status,
        qwen_config=QwenConfig(
            model=settings.qwen_model,
            ollama_url=settings.ollama_url,
            relevance_threshold=settings.qwen_relevance_threshold,
        ),
        openai_config=OpenAIConfig(
            filter_model=openai_models.filter,
            classifier_model=openai_models.classifier,
            synthesizer_model=openai_models.synthesizer,
            daily_budget_usd=settings.daily_llm_budget_usd,
            key_present=bool(settings.openai_api_key),
        ),
    )
