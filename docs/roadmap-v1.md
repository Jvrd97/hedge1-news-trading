# hedge1 — v1 Roadmap

**Status**: Draft (post `/grill-me` v1 tracer scope, 2026-05-13)
**Owner**: solo dev
**Source of truth**: `docs/architecture/`, `docs/adr/`

Roadmap — это тонкий sequencing-документ. Каждый slice — самостоятельный vertical cut. Перед началом slice #N обязательно `/grill-me` → `/write-prd` → `/prd-to-issues`. Roadmap пересматривается после каждого merge.

## Слайсы

| # | Slice | Scope (one-liner) | Adds (module / infra) | ADR impact |
|---|-------|-------------------|------------------------|------------|
| 1 | Tracer bullet | News → Qwen → GPT-4o → demo trade с TP/SL → dashboard | base platform (postgres, ollama, web, scheduler) | ADR-0021, ADR-0022 (new) |
| 2 | Trade-close events | WS listener в FastAPI обновляет `trades.closed_at` + `closed_price` real-time | WebSocket listener (background task в hedge1-web) | (existing ADR-0006) |
| 3 | News similarity | `news.find_similar` через Qdrant — similar news context для Strong LLM | Qdrant container, `news_embeddings` collection | (existing ADR-0008) |
| 4 | Market context | `market.get_recent_ohlc` — OHLC context для Strong LLM | `market/` модуль активный, `ohlc_cache` table | — |
| 5 | Notifier | Telegram bot — alerts на signal generated / trade placed / trade closed / critical error | `notifier/` модуль | — |
| 6 | Multi-source news | NewsAPI + Finnhub + EODHD + `source_watermarks` table | `news/adapters/*`, watermark table | — |
| 7 | Multi-asset | BRENT, QQQ, JETS, XLE — fan-out per asset через `asyncio.gather` + Semaphore | fan-out logic в orchestrator | — |
| 8 | Real risk module | Confidence-driven sizing + exposure caps + drawdown alerts (replace risk-stub) | `risk/` модуль полный | future ADR |
| 9 | LLM fallback chain | Claude as Strong LLM fallback + full ADR-0013 impl + улучшения cost cap | `analysis/adapters/anthropic.py` | (existing ADR-0013, ADR-0015) |
| 10 | Live trading mode | Production execution с двумя env-флагами + extra safeguards (ADR-0018) | safeguards layer, live mode pathways | (existing ADR-0018) |

## Принципы планирования

- **Vertical slices** — каждый slice touches schema + service + API + UI, не горизонтальный layer-by-layer.
- **Standalone value** — после каждого slice'а система работает на shipped уровне. Никаких "слой готов, ждём остальное".
- **JIT alignment** — детальный PRD пишется непосредственно перед slice'ом, не наперёд. Roadmap может перестраиваться.
- **One ticket = one session** — `/clear` между slice'ами.
- **ADR-first** — если slice вносит решение, которое противоречит existing ADR — обновляем ADR в том же slice'е, не явочно.

## Не в v1 (deferred)

- Mobile app
- Multi-user / auth
- Backtesting infrastructure
- Strategy ensembles
- Reconciliation cron (по ADR-0009 не планируется)
- Auth layer (single-user, local home server)
