# Prices intraday + indicators module (split 2/3 from multi-asset-signal-binding)

**Type**: AFK
**Priority**: medium — самостоятельная инфраструктура; нужна для split 3/3 (synthesizer prompt получает intraday OHLC + RSI/MA).
**Blocked by**: nothing (можно параллельно со split 1/3)
**Estimated**: M (candles migration + Capital.com wiring + indicators pure functions + tests)
**Source**: chat 2026-05-16 grilling — split от `multi-asset-signal-binding.md`.

## Context

`prices.api.get_history(epic) -> list[Candle]` сейчас отдаёт всю историю с resolution=DAY. Capital.com client (`shared/clients/capital_com/client.py:252`) уже умеет `resolution` parameter (MINUTE/HOUR/DAY) и `max_bars`, но prices API не пробрасывает.

Synthesizer (split 3/3) хочет последние N=24 HOUR bar + RSI(14) + SMA(20) для prompt. Без intraday и indicators модуля split 3 не закроется.

Indicators сейчас нет ни в одном модуле (greenfield).

## Desired behaviour

- `prices.api.get_history(epic, resolution: str = "DAY", limit: int | None = None) -> list[Candle]`.
- `candles` table несёт `resolution` колонку, UNIQUE(epic, ts, resolution). Существующие rows backfill'ятся как `DAY`.
- Backfill/refresh job умеет HOUR (либо новый CLI command, либо параметр существующего).
- `prices/indicators.py` экспортирует pure functions: `rsi(closes: list[Decimal], period: int) -> Decimal`, `sma(closes: list[Decimal], period: int) -> Decimal`, `ema(closes, period)` (если просто).
- Indicators живут в `prices/` (source of truth — OHLC).

## Plan (vertical slice)

### 1. Migration: `candles.resolution`
```python
op.add_column(
    "candles",
    sa.Column("resolution", sa.String(8), nullable=False, server_default="DAY"),
)
op.drop_constraint("uq_candles_epic_ts", "candles", type_="unique")  # if exists
op.create_unique_constraint(
    "uq_candles_epic_ts_resolution", "candles", ["epic", "ts", "resolution"]
)
op.create_index("ix_candles_epic_resolution_ts", "candles", ["epic", "resolution", "ts"])
```
Downgrade: восстановить старый UNIQUE, drop колонку.

### 2. `prices/models.py` — добавить `resolution: Mapped[str]`.

### 3. `prices/api.py` + `services.py`
- `get_history(epic, resolution="DAY", limit=None)` — фильтр по resolution, последние `limit` bar.
- `backfill_history(epic, resolution="DAY", max_bars=1000)` — extend существующий backfill.

### 4. Capital.com client wiring
- Уже умеет `resolution` + `max_bars`. Пробросить из prices service.

### 5. `prices/indicators.py` (new)
```python
from decimal import Decimal

def sma(closes: list[Decimal], period: int) -> Decimal: ...
def ema(closes: list[Decimal], period: int) -> Decimal: ...
def rsi(closes: list[Decimal], period: int) -> Decimal: ...
```
- Pure functions. Numpy не обязателен — Decimal-based, 5-10 строк каждая.
- Raise `ValueError` если `len(closes) < period`.

### 6. CLI / scheduler
- Если есть периодический backfill job — добавить HOUR в его расписание (или новый CLI command `backfill-intraday`).

### 7. Tests
- Unit: `test_indicators.py` — известные fixture (e.g. RSI=70 на классическом примере, SMA=среднее).
- Unit: indicators raise при недостатке данных.
- Integration: `test_prices_backfill.py` extended — backfill HOUR + DAY одновременно, UNIQUE не падает.
- Integration: `get_history(epic, resolution="HOUR", limit=24)` возвращает ровно 24.

## Acceptance

- [ ] Миграция reversible.
- [ ] `prices.api.get_history` принимает resolution + limit.
- [ ] HOUR bar backfill работает (CLI или scheduler).
- [ ] `prices/indicators.py` экспортирует rsi/sma/ema с тестами.
- [ ] `mypy --strict` / `ruff` / pytest зелёные.
