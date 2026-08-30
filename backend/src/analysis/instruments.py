# [review:need-review] run11-05-asset-mention-check
# summary: instrument labels for prompts + term dictionary for the mention check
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

import re
from collections.abc import Mapping, Sequence

# epic -> rendered label, e.g. "BTTUSD (BitTorrent, CRYPTOCURRENCIES)".
InstrumentLabels = Mapping[str, str]

# epic -> casefolded terms that count as naming that instrument in an article.
InstrumentTerms = Mapping[str, tuple[str, ...]]

# A one- or two-letter fragment of a broker name ("US", "AT") carries no
# meaning of its own and would match half the newswire.
_MIN_TERM_LEN = 3

# Broker-name boilerplate: present in `instrumentName` for market-structure
# reasons, never a sign that an article is about that instrument.
_GENERIC_NAME_WORDS = frozenset(
    {
        "and",
        "cash",
        "company",
        "corp",
        "corporation",
        "for",
        "futures",
        "group",
        "holdings",
        "inc",
        "index",
        "ltd",
        "plc",
        "share",
        "shares",
        "spot",
        "stock",
        "the",
    }
)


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


def build_mention_terms(epic: str, name: str | None) -> tuple[str, ...]:
    """Words that count as naming this instrument in an article body.

    Built from the broker's `instrumentName`, never from the operator-set
    `keyword` column: a keyword is a *search* term ("bitcoin" harvests news
    for the BTTUSD row) and would confirm exactly the mislabelling this
    check exists to find.

    The full name is kept as one phrase and its significant words are added
    separately, because a newswire writes "crude oil", not "US Crude Oil
    Spot". Ambiguity is one-sided by design: a common word like "natural"
    can produce a false *mention*, which only ever costs us a missing log
    line, while a missing term produces a false alarm we would chase.
    """
    terms: list[str] = []

    def _add(term: str) -> None:
        folded = term.casefold().strip()
        if folded and folded not in terms:
            terms.append(folded)

    _add(epic)
    if name:
        _add(name)
        for word in re.split(r"\W+", name):
            if len(word) >= _MIN_TERM_LEN and word.casefold() not in _GENERIC_NAME_WORDS:
                _add(word)
    return tuple(terms)


def asset_is_mentioned(text: str, terms: Sequence[str]) -> bool:
    """True when any term appears in `text` as a whole word.

    Whole-word matching is what separates "Gold" from "Goldman Sachs". An
    empty term list means we know nothing about the instrument, which is
    reported as "not mentioned" — the caller decides whether that is worth
    a log line.
    """
    haystack = text.casefold()
    return any(
        re.search(rf"(?<!\w){re.escape(term)}(?!\w)", haystack) is not None
        for term in terms
    )


__all__ = [
    "InstrumentLabels",
    "InstrumentTerms",
    "asset_is_mentioned",
    "build_mention_terms",
    "describe_assets",
    "format_instrument_label",
]
