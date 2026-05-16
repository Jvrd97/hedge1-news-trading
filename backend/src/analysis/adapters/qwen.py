"""Ollama Qwen adapter. Returns None on any error (fail-closed)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

import httpx

from src.analysis.concurrency import qwen_semaphore

logger = logging.getLogger(__name__)

_PROMPT_TEXT_LIMIT = 9000
_TRUNCATION_MARKER = "...(truncated)"

_PROMPT_TEMPLATE = (
    "You are a trading relevance filter. The system trades three CFDs:\n"
    "  US500     — S&P 500 index CFD\n"
    "  GOLD      — spot gold (XAU/USD)\n"
    "  OIL_CRUDE — WTI crude oil\n\n"
    "Decide if the news could plausibly move ANY of these in the next 1-24 hours.\n"
    "These markets are global — non-US news IS relevant when it affects supply,\n"
    "demand, or risk premium for the instruments above.\n\n"
    "RELEVANT examples:\n"
    "  - Fed / ECB / BoJ policy, rates, inflation, employment, GDP, PMI\n"
    "  - S&P 500 large-cap earnings, equity-market moves, risk-on/risk-off\n"
    "  - Gold demand or supply ANYWHERE (India/China imports, central-bank buying,\n"
    "    mining output, ETF flows, jewellery demand, Barrick/Newmont news)\n"
    "  - Oil supply or demand (OPEC+, US shale, China demand, sanctions, refinery\n"
    "    outages, inventories, pipeline/shipping disruptions)\n"
    "  - Geopolitics that move safe-haven flows or commodity premiums\n"
    "    (Middle East, Russia/Ukraine, US-China trade, tariffs)\n"
    "  - USD strength/weakness — it inversely drives gold and oil\n\n"
    "IRRELEVANT examples:\n"
    "  - Sports, celebrity, entertainment, local crime, weather, lifestyle\n"
    "  - Pure tech product reviews unrelated to mega-cap earnings\n"
    "  - Local infrastructure / transport that does not affect global supply\n\n"
    "Be permissive: when in doubt, mark relevant with moderate confidence.\n\n"
    "Title: {title}\n"
    "Snippet: {snippet}\n\n"
    "Text: {text}\n\n"
    'Respond with JSON only: {{"relevant": <true|false>, "confidence": <0.0-1.0>}}'
)


@dataclass
class QwenResult:
    relevant: bool
    confidence: float
    prompt_tokens: int
    completion_tokens: int


class QwenClient:
    def __init__(self, http: httpx.AsyncClient, ollama_url: str, model: str) -> None:
        self._http = http
        self._base = ollama_url.rstrip("/")
        self._model = model

    @property
    def model(self) -> str:
        return self._model

    async def filter(self, title: str, snippet: str, text: str) -> QwenResult | None:
        """Call Ollama /api/generate. Returns None when Qwen is unavailable."""
        prompt = _PROMPT_TEMPLATE.format(
            title=title,
            snippet=snippet,
            text=_truncate_text_for_prompt(text) or "(no text)",
        )
        try:
            async with qwen_semaphore():
                resp = await self._http.post(
                    f"{self._base}/api/generate",
                    json={
                        "model": self._model,
                        "prompt": prompt,
                        "format": "json",
                        "stream": False,
                    },
                    timeout=30.0,
                )
            resp.raise_for_status()
            data = resp.json()
            raw: dict[str, object] = json.loads(str(data["response"]))
            return QwenResult(
                relevant=bool(raw.get("relevant", False)),
                confidence=float(str(raw.get("confidence", 0.0))),
                prompt_tokens=int(str(data.get("prompt_eval_count", 0))),
                completion_tokens=int(str(data.get("eval_count", 0))),
            )
        except Exception as exc:
            logger.warning("qwen unavailable — fail-closed: %r", exc)
            return None


def _truncate_text_for_prompt(text: str) -> str:
    if len(text) <= _PROMPT_TEXT_LIMIT:
        return text
    return text[:_PROMPT_TEXT_LIMIT] + _TRUNCATION_MARKER
