# [review:need-review] run11-01-epic-instrument-names
# summary: human-readable instrument labels rendered from epic + broker name + asset class
"""Human-readable instrument labels for LLM prompts.

A bare Capital.com epic is ambiguous to a language model: `BTTUSD` reads like
Bitcoin to anything that has not memorised the broker's ticker table, which is
how a Bitcoin headline ended up classified as BitTorrent. Every prompt that
shows the tradeable set renders the epic together with the broker's
`instrumentName` and `instrumentType` instead.

The epic stays the identifier — JSON-schema enums, DB rows and downstream
routing keep using it verbatim. The label only ever decorates prompt text.
"""

from __future__ import annotations

from collections.abc import Mapping

# epic -> rendered label, e.g. "BTTUSD (BitTorrent, CRYPTOCURRENCIES)".
InstrumentLabels = Mapping[str, str]


def format_instrument_label(
    epic: str, name: str | None, asset_class: str | None
) -> str:
    """Render one instrument for a prompt. Falls back to the bare epic when the
    broker gave us neither a name nor a type (rows loaded before the name
    columns existed, until the next epics refresh)."""
    parts = [p for p in (name, asset_class) if p]
    if not parts:
        return epic
    return f"{epic} ({', '.join(parts)})"


def describe_assets(assets: tuple[str, ...], labels: InstrumentLabels | None) -> str:
    """Comma-joined asset list for a system prompt, labelled where known."""
    if not assets:
        return "(none configured)"
    if not labels:
        return ", ".join(assets)
    return ", ".join(labels.get(asset, asset) for asset in assets)


__all__ = ["InstrumentLabels", "describe_assets", "format_instrument_label"]
