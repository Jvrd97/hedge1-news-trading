# [review:need-review] security-hardening
# summary: unit — EpicPatch bounds leverage to 1..MAX_LEVERAGE before it reaches sizing.
"""Unit: the epics admin PATCH refuses leverage the broker would never grant.

Leverage multiplies straight into position size (`risk/services.py`), so an
unbounded integer from the admin form is an unbounded position.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from src.shared.clients.capital_com.api import EpicPatch
from src.shared.clients.capital_com.models import MAX_LEVERAGE, MIN_LEVERAGE


@pytest.mark.parametrize("value", [MIN_LEVERAGE, MAX_LEVERAGE])
def test_bounds_are_accepted(value: int) -> None:
    assert EpicPatch(leverage=value).leverage == value


@pytest.mark.parametrize("value", [0, -1, MAX_LEVERAGE + 1, 1000])
def test_out_of_range_is_rejected(value: int) -> None:
    with pytest.raises(ValidationError):
        EpicPatch(leverage=value)


def test_leverage_may_be_omitted() -> None:
    assert EpicPatch(tradeable=True).leverage is None


CAPITAL_COM_RETAIL_INDEX_CAP = 20


def test_retail_cap_matches_capital_com_index_limit() -> None:
    assert MAX_LEVERAGE == CAPITAL_COM_RETAIL_INDEX_CAP
