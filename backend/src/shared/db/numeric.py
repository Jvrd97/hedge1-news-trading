# [review:need-review] run11-03-price-precision
# summary: single Numeric width for every column that stores an instrument
# price, so the prices -> signals -> intents -> trades chain cannot narrow.
"""Column width for stored instrument prices.

`Numeric(18, 4)` was inherited from the first equity-only slice. Four decimals
silently round a sub-cent instrument to zero — BTTUSD at 2.844E-7 was stored as
`0.0000`, which then fed the indicators as a flat series and the LLM prompt as a
free asset. Scale 12 covers every instrument Capital.com quotes; precision 28
leaves 16 integer digits, more than any quote needs.

Every column carrying an absolute price uses `PRICE_NUMERIC`, so widening the
chain later means changing one constant plus one migration. Percentages,
confidences and account balances keep their own widths — they are not prices.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import Numeric

PRICE_PRECISION = 28
PRICE_SCALE = 12

# SQLAlchemy type objects are immutable and shareable across columns.
PRICE_NUMERIC: Numeric[Decimal] = Numeric(PRICE_PRECISION, PRICE_SCALE)
