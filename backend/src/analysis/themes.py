# [review:need-review] news-themes
# summary: themes as the filter/classifier prompts see them — basket intersected
# with the tradeable set, rendered into prompt blocks.
"""Thematic shocks for the stage-1 prompts.

A theme ("AI disrupts proprietary software") maps news that names no
instrument to a basket of epics it moves. The prompts only ever see the part
of the basket that is tradeable right now: a basket member the broker does not
list, or that the operator switched off, cannot be the classifier's answer, so
naming it would only invite a schema rejection.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from src.analysis.instruments import InstrumentLabels, describe_assets


class ThemeSource(Protocol):
    """What a stored theme must expose (structurally: `news.models.NewsTheme`)."""

    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def epics(self) -> Sequence[str]: ...

    @property
    def direction_hint(self) -> str | None: ...


@dataclass(frozen=True, slots=True)
class ThemePrompt:
    """One theme as the prompts render it. `basket` holds tradeable epics only,
    in the order the operator listed them (most exposed first)."""

    name: str
    description: str
    basket: tuple[str, ...]
    direction_hint: str | None = None


def build_theme_prompts(
    themes: Iterable[ThemeSource], tradeable: Collection[str]
) -> tuple[ThemePrompt, ...]:
    """Intersect each basket with the tradeable set; drop themes left empty.

    A theme with no tradeable member cannot move anything the system trades,
    so it would only widen the filter for nothing.
    """
    allowed = set(tradeable)
    prompts: list[ThemePrompt] = []
    for theme in themes:
        basket = tuple(dict.fromkeys(e for e in theme.epics if e in allowed))
        if not basket:
            continue
        prompts.append(
            ThemePrompt(
                name=theme.name,
                description=theme.description,
                basket=basket,
                direction_hint=theme.direction_hint,
            )
        )
    return tuple(prompts)


def _describe_theme(theme: ThemePrompt, labels: InstrumentLabels | None) -> str:
    line = f"- {theme.name}: {theme.description.strip()}".rstrip()
    line += f" Basket: {describe_assets(theme.basket, labels)}."
    if theme.direction_hint is not None:
        line += f" Typical effect on the basket: {theme.direction_hint}."
    return line


def _theme_lines(themes: Sequence[ThemePrompt], labels: InstrumentLabels | None) -> str:
    return "\n".join(_describe_theme(t, labels) for t in themes)


def filter_theme_block(
    themes: Sequence[ThemePrompt], labels: InstrumentLabels | None = None
) -> str:
    """Filter-prompt section; empty string when there are no themes."""
    if not themes:
        return ""
    return (
        "THEMATIC SHOCKS — the operator tracks these sector and macro themes."
        " A story that materially advances one of them is RELEVANT even when"
        " it names no listed instrument (e.g. an AI agent rebuilding a"
        " commercial software suite is relevant to the incumbent vendors in"
        " that basket). Score its `impact` by how hard it hits the basket as a"
        " whole: a concrete, dated development is 0.6-0.8, a market-wide"
        " repricing of the theme up to 1.0, vague trend commentary 0.3 or"
        " below.\n"
        f"{_theme_lines(themes, labels)}\n"
    )


def classifier_theme_block(
    themes: Sequence[ThemePrompt], labels: InstrumentLabels | None = None
) -> str:
    """Classifier-prompt section; empty string when there are no themes."""
    if not themes:
        return ""
    return (
        "THEMATIC SHOCKS — when the news names no listed instrument but"
        " materially advances one of these themes, pick ONE asset from that"
        " theme's basket: the most liquid and most directly exposed member"
        " (baskets are listed most exposed first). Use the typical effect as"
        " a prior for the direction, but let the article decide.\n"
        f"{_theme_lines(themes, labels)}\n"
    )


__all__ = [
    "ThemePrompt",
    "ThemeSource",
    "build_theme_prompts",
    "classifier_theme_block",
    "filter_theme_block",
]
