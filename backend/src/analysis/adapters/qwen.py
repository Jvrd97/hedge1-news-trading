"""Ollama Qwen adapter. Returns None on any error (fail-closed)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

_PROMPT_TEXT_LIMIT = 9000
_TRUNCATION_MARKER = "...(truncated)"

_PROMPT_TEMPLATE = (
    "You are a trading relevance filter for a US-equities trading system.\n"
    "The system trades S&P 500 ETF (SPY), QQQ, IWM, DIA, GLD, TLT.\n"
    "Decide if the news could plausibly move any of these instruments in the\n"
    "next 1-24 hours: macro / Fed / inflation / equity-market / commodity / bond\n"
    "headlines = relevant; celebrity / sports / crime / non-US-local = irrelevant.\n\n"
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
            logger.warning("qwen unavailable — fail-closed: %s", exc)
            return None


def _truncate_text_for_prompt(text: str) -> str:
    if len(text) <= _PROMPT_TEXT_LIMIT:
        return text
    return text[:_PROMPT_TEXT_LIMIT] + _TRUNCATION_MARKER
