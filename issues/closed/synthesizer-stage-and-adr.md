# Synthesizer stage (GPT-5.5 #2) + ADR-0024 (split 3/3 from multi-asset-signal-binding)

**Type**: AFK
**Priority**: medium — финал two-stage схемы; без него split 1/3 уже работоспособен (classifier пишет signals напрямую), но без synthesizer'а нет per-tick aggregation с prices+indicators.
**Blocked by**: `signal-epic-binding-classifier-stage` (split 1/3) AND `prices-intraday-and-indicators` (split 2/3) — оба должны быть в `closed/`.
**Estimated**: L (asset_synthesis migration + synth service + Phase 2 wiring + signals writer swap + UI footer + ADR-0024)
**Source**: chat 2026-05-16 grilling — split от `multi-asset-signal-binding.md`.

## Context

После split 1/3 + 2/3 есть:
- Classifier пишет per-news verdict в `news_classifications` и (interim) пишет signal напрямую если `asset != NONE`.
- `prices.get_history(epic, "HOUR", 24)` + `prices/indicators.{rsi,sma}` доступны.
- `orchestrator_runs` table со stable `tick_id`.

Этот тикет добавляет **GPT-5.5 #2 synthesizer** — per asset per tick, видит pack новостей классифицированных под этот asset + quote + 24 HOUR bar + RSI/SMA → финальный signal.

Signals теперь пишет synthesizer (не classifier). Classifier остаётся source-of-truth для per-news verdict в `news_classifications`.

## Desired behaviour

```
classifier (split 1) : news → news_classifications row (per news)
                       group by asset within current tick
synthesizer (this)   : (tick_id, asset, news_pack, quote, ohlc[24], rsi, sma) → signal row
                       UNIQUE(tick_id, asset) — idempotent re-run
```

- Synthesizer вызывается per asset per tick (до 3 раз per tick — US500, GOLD, OIL_CRUDE).
- Если для asset нет ни одной classification с этим asset в текущем tick'е — synth не вызывается.
- Synth входы: news pack (raw title+snippet для классифицированных под этот asset news в текущем tick'е + classifier verdict per news), current quote, last 24 HOUR OHLC, RSI(14), SMA(20).
- Synth output: `(direction BUY|SELL|NONE, confidence, rationale)`. Если `NONE` — signal не пишется. Если BUY/SELL — пишется signal row.
- Failure mode: per-asset independent. US500 synth упал → GOLD/OIL_CRUDE идут. Логируем + `notifier.alert`.
- Classifier больше не пишет signals (только `news_classifications`).
- Live-feed UI: per-tick footer с 0..3 финальными synth-сигналами (плюс существующие per-news entries из split 1).

## Plan (vertical slice)

### 1. Migration: `asset_synthesis`
```python
op.create_table(
    "asset_synthesis",
    sa.Column("id", sa.BigInteger, primary_key=True),
    sa.Column("tick_id", sa.BigInteger, sa.ForeignKey("orchestrator_runs.id"), nullable=False),
    sa.Column("asset", sa.String(32), nullable=False),
    sa.Column("signal_id", sa.BigInteger, sa.ForeignKey("signals.id"), nullable=True),
    sa.Column("direction", sa.String(8), nullable=True),  # NULL when NONE
    sa.Column("confidence", sa.Numeric(5, 4), nullable=True),
    sa.Column("rationale", sa.Text, nullable=True),
    sa.Column("model", sa.String(64), nullable=False),
    sa.Column("raw_response", sa.JSON, nullable=False),
    sa.Column("latency_ms", sa.Integer, nullable=False),
    sa.Column("cost_usd", sa.Numeric(10, 6), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.UniqueConstraint("tick_id", "asset", name="uq_asset_synthesis_tick_asset"),
)
```

### 2. `analysis/synthesizer.py` (new)
- `synthesize_for_asset(session, tick_id, asset, classifications, quote, ohlc_bars, indicators) -> Synthesis | None`.
- DTO `Synthesis`: direction, confidence, rationale, model, raw_response, latency, cost.
- `OpenAIClient.synthesize(asset, news_pack, quote, ohlc, rsi, sma) -> dict` — новый метод. Prompt: "Given these news classifications for {asset}, current price, and indicators, output JSON `{direction: BUY|SELL|NONE, confidence, rationale}`."
- Repo: `persist_synthesis(session, tick_id, asset, synth) -> int | None` — пишет `asset_synthesis` row + (если direction != NONE) `signals` row, возвращает signal_id.

### 3. Classifier signals-writing swap
- В split 1 classifier писал signal сам. Здесь убрать: classifier пишет только `news_classifications`. Signal пишет synthesizer.
- `risk` continues reading signals — контракт не меняется.

### 4. `orchestrator/services.py` Phase 2 extension
- После classifier-loop: `classifications_by_asset: dict[str, list[Classification]] = group_by(asset)`.
- Для каждого asset с непустым list:
  - `quote = await prices.get_current_quote(epic)` (уже есть).
  - `bars = await prices.get_history(epic, "HOUR", 24)`.
  - `rsi_val = indicators.rsi([b.close for b in bars], 14)`, `sma_val = indicators.sma(..., 20)`.
  - `await analysis.synthesize_for_asset(session, tick_id, asset, ...)`.
- Try/except per asset — failure одного не блокирует другие. Лог + `notifier.alert`.

### 5. `orchestrator/progress.py` + dashboard DTO
- `FeedItem` shape расширить: footer per-tick `synth_signals: list[{asset, direction, confidence}]`.

### 6. Frontend `PipelineProgress.tsx`
- Per-tick footer: рендер 0..3 synth-сигналов (асет-бадж + dir + conf).

### 7. ADR-0024 (new)
- `docs/adr/0024-two-stage-gpt-analysis.md`: classifier + synthesizer, why two stages, idempotency keys, failure semantics.
- Update cross-refs в ADR-0013 (filter fallback), ADR-0015 (cost cap), ADR-0023 (analysis flow — supersedes).

### 8. Tests
- Unit: `synthesize_for_asset` для US500 — happy path (BUY), NONE-path, multiple classifications aggregation.
- Unit: synthesizer вызывается только для assets с непустыми classifications.
- Integration: `test_analysis_pipeline.py` end-to-end — tick с 5 news → 5 classifications → N synth calls → 0..3 signals.
- Integration: re-run того же tick'а не дублирует `asset_synthesis` (UNIQUE handled).
- Integration: synth failure для US500 — GOLD/OIL_CRUDE проходят, signals для них пишутся, US500 alert вылетает.

## Acceptance

- [ ] Миграция reversible.
- [ ] `asset_synthesis` UNIQUE(tick_id, asset) — re-run idempotent.
- [ ] `signals` пишет только synthesizer; classifier больше signals не трогает.
- [ ] Phase 2 tick: до 3 synth-вызовов (по числу assets с классифицированными news).
- [ ] Per-asset failure isolation: один упал → другие идут, alert вылетает.
- [ ] Live-feed UI: per-tick footer с 0..3 synth signals.
- [ ] ADR-0024 написан, cross-refs обновлены.
- [ ] `mypy --strict` / `ruff` / pytest зелёные.
