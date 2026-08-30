# [review:need-review] run11-07-veto-calibration
# summary: the vote schemas and the vote prompt must define what confidence means
# on a NONE verdict, because that number drives the critic veto.
"""Unit: confidence on a NONE vote must be defined for the model.

`aggregate()` fires the critic veto on `direction=NONE and confidence >= threshold`,
so on a NONE vote the number means "how disqualifying is my objection" — not
"how sure am I about a trade". Nothing told the model that, so the field was
filled by guesswork and the threshold could not be calibrated against it.

Both vote schemas are shared by every adapter (OpenAI, OpenRouter, Claude CLI),
so describing the field once there covers all three seats.
"""

from __future__ import annotations

from typing import Any, cast

from src.analysis.adapters.openai import (
    _VOTE_JSON_SCHEMA,
    _VOTE_WITH_PRICES_JSON_SCHEMA,
)
from src.analysis.consilium.moderator import CRITIC_AGENT, _vote_messages


def _confidence_description(wrapper: dict[str, object]) -> str:
    schema = cast(dict[str, Any], wrapper["schema"])
    field = cast(dict[str, Any], schema["properties"]["confidence"])
    return cast(str, field.get("description", ""))


def test_both_vote_schemas_describe_confidence_on_none() -> None:
    for wrapper in (_VOTE_JSON_SCHEMA, _VOTE_WITH_PRICES_JSON_SCHEMA):
        description = _confidence_description(wrapper).lower()
        assert "none" in description, wrapper["name"]
        assert "objection" in description, wrapper["name"]


def test_both_vote_schemas_describe_direction() -> None:
    for wrapper in (_VOTE_JSON_SCHEMA, _VOTE_WITH_PRICES_JSON_SCHEMA):
        schema = cast(dict[str, Any], wrapper["schema"])
        direction = cast(dict[str, Any], schema["properties"]["direction"])
        assert direction.get("description"), wrapper["name"]


def test_vote_prompt_states_the_none_confidence_meaning() -> None:
    messages = _vote_messages(CRITIC_AGENT, "context", [])
    prompt = " ".join(m["content"] for m in messages).lower()
    assert "none" in prompt
    assert "objection" in prompt
