"""Maps the internal asset universe to Capital.com epics.

The classifier (analysis/) picks one of these epics per news item. Risk consumes
`signal.asset` as the epic string directly; this module exposes `resolve_epic`
for downstream consumers that need price decimals or other epic metadata.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.execution.enums import AssetCode


class UnsupportedAssetError(Exception):
    """Raised when an asset has no Capital.com epic mapping."""


@dataclass(frozen=True)
class CapitalEpic:
    """A Capital.com instrument: its epic string and the price decimal precision."""

    epic: str
    price_decimals: int


ASSET_TO_CAPITAL: dict[AssetCode, CapitalEpic] = {
    AssetCode.US500: CapitalEpic(epic="US500", price_decimals=1),
    AssetCode.GOLD: CapitalEpic(epic="GOLD", price_decimals=2),
    AssetCode.OIL_CRUDE: CapitalEpic(epic="OIL_CRUDE", price_decimals=2),
}


def resolve_epic(asset: AssetCode) -> CapitalEpic:
    """Return the Capital.com epic for an asset, or raise `UnsupportedAssetError`."""
    try:
        return ASSET_TO_CAPITAL[asset]
    except KeyError as exc:
        raise UnsupportedAssetError(
            f"No Capital.com epic mapped for asset {asset!r}."
        ) from exc
