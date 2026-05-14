"""Maps the internal asset universe to Capital.com epics.

Slice #1 is a single-asset tracer: only SPY is mapped (to the `US500` epic,
user-confirmed). Other `AssetCode` members exist in the enum but resolving them
raises `UnsupportedAssetError` until slice #7 wires multi-asset execution. This
file is hand-edited — there is no auto-discovery.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.execution.enums import AssetCode


class UnsupportedAssetError(Exception):
    """Raised when an asset has no Capital.com epic mapping yet."""


@dataclass(frozen=True)
class CapitalEpic:
    """A Capital.com instrument: its epic string and the price decimal precision."""

    epic: str
    price_decimals: int


# slice #1 maps only SPY. US500 epic + 1 price decimal are user-confirmed.
ASSET_TO_CAPITAL: dict[AssetCode, CapitalEpic] = {
    AssetCode.SPY: CapitalEpic(epic="US500", price_decimals=1),
}

# The single asset the slice #1 tracer trades. The orchestrator analyses all news
# against the SPY quote, so every signal it produces is, in practice, about SPY;
# multi-asset resolution from `signal.asset` is slice #7.
TRACER_ASSET: AssetCode = AssetCode.SPY


def resolve_epic(asset: AssetCode) -> CapitalEpic:
    """Return the Capital.com epic for an asset, or raise `UnsupportedAssetError`."""
    try:
        return ASSET_TO_CAPITAL[asset]
    except KeyError as exc:
        raise UnsupportedAssetError(
            f"No Capital.com epic mapped for asset {asset!r} (slice #1 maps only SPY)."
        ) from exc
