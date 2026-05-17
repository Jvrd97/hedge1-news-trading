# Brain Dump Triage: 2026-05-14 — Tickers Page

**Source**: brain-dumps/2026-05-14-tickers-page.md | ~210 words
**Triaged**: 2026-05-14T00:00:00Z

## Summary
The dump is mostly about a new frontend "tickers" page showing long daily-candle history for the 5 watched instruments, plus three smaller side-items: an investigation of how ticker data reaches the AI module, a persistent pipeline-countdown header widget, and replacing GDELT with a different news/data provider. Suggested first move: run the AI-module data-flow spike (concern 2), since it likely informs the data-source decision for the main page.

## Concerns

### 1. Tickers history page (5 instruments, ~500d–2y daily candles) (In Progress)
- **Type**: Feature (PRD)
- **Scope**: large
- **Needs /grill-me**: yes (data source unclear — WebSocket vs REST history; storage strategy for 2y of candles; UI scope)
- **Blocks**: none
- **Blocked by**: 2 (spike informs data-source decision)

**Already decided** (from dump):
- New dedicated frontend page, separate from existing pages.
- Covers exactly the 5 currently-watched instruments.
- Ticker switching UI required.
- Target history depth: ~500 days minimum, 2 years daily candles if obtainable.
- Capital.com WebSocket is a candidate data source to "separately verify".

**Open questions** (need answers before grilling):
- Is Capital.com WebSocket actually the source, or REST historical-prices endpoint? (WS is typically streaming, not 2y backfill.)
- Where are daily candles stored — new table, cache, or fetched live per page load?
- Does this cross all layers (schema + service + api.py + UI) per vertical-slice rule, or is it read-only against existing data?
- Which module owns this — `market/`? New module?

**Suggested entrypoint**:
```
/grill-me New frontend tickers page: switchable view of ~500d–2y daily candle history for the 5 watched instruments. Need to decide data source (Capital.com WS vs REST history), storage, and owning module.
```

### 2. Spike: where/how ticker data flows into AI module (IN PROGRESS) (Done)
- **Type**: Question (spike)
- **Scope**: small
- **Needs /grill-me**: no (investigation only, text/code reading)
- **Blocks**: 1
- **Blocked by**: none

**Already decided** (from dump):
- User believes ticker data already feeds the AI module — wants to confirm.

**Open questions** (need answers before grilling):
- "In what mode is it displayed" — does this mean AI-tab frontend rendering, or the data format passed into `analysis/`?

**Suggested entrypoint**:
```
/grill-me  (not needed — run as direct investigation: trace ticker data path into analysis/ and the AI tab, report current shape/mode)
```

### 3. Persistent header widget: countdown to next pipeline run
- **Type**: Feature (PRD, small)
- **Scope**: small
- **Needs /grill-me**: maybe (small UI, but needs a decision on where "next run time" comes from — see Friction)
- **Blocks**: none
- **Blocked by**: none

**Already decided** (from dump):
- Widget lives top-right, visible on all pages.
- Shows time remaining until next pipeline run.

**Open questions** (need answers before grilling):
- Pipeline is triggered by external cron (ADR-0010, no in-process scheduler) — where does the frontend learn the next-run timestamp? Backend endpoint? Hardcoded hourly cadence?
- Is last-run time already exposed anywhere?

**Suggested entrypoint**:
```
/grill-me Header widget showing countdown to next hourly pipeline run, on all pages. Need to define how next-run time is derived given external-cron architecture (ADR-0010).
```

### 4. Replace GDELT with API-level news/data provider (done)
- **Type**: Refactor (possibly ADR if it changes the analysis/ provider contract)
- **Scope**: medium
- **Needs /grill-me**: yes (provider swap touches analysis/ ingestion; may need ADR)
- **Blocks**: none
- **Blocked by**: nonew

**Already decided** (from dump):
- GDELT is being dropped — works poorly, has limitations.
- A replacement provider was already chosen by the user.
- An env var `current_API` already exists for the replacement.

**Open questions** (need answers before grilling):
- Which provider is the replacement? (Not named in dump.)
- Is `current_API` a feature flag (switch between providers) or a hard cutover?
- Does the new provider's data shape match the existing GDELT adapter interface, or does the `analysis/` ingestion contract change?

**Suggested entrypoint**:
```
/grill-me Replace GDELT provider with the API-level provider behind env var current_API. Need provider name, whether current_API is a flag or cutover, and whether the analysis/ ingestion contract changes (possible ADR).
```

## Suggested Order

1. **NOW**: Concern 2 — small spike, no grilling, and it de-risks the data-source decision for concern 1.
2. **PARALLEL** (independent quick-wins): Concern 3 and Concern 4 — neither blocks nor is blocked by others; can run in separate sessions alongside the spike.
3. **AFTER 2**: Concern 1 — the main feature; grill once the AI-module data-flow picture and data-source viability are known.
4. **DEFER**: none — user did not defer anything.

## Friction Points

- **Pre-decision needed (concern 1)**: "Capital.com WebSocket" is named as the data source, but WebSocket is a streaming channel — pulling 500d–2y of historical daily candles is a REST `prices` job, not WS. User needs to pick: WS for live + REST for backfill, or REST only. This blocks meaningful grilling.
- **Architecture tension (concern 3)**: ADR-0010 says external cron, CLI stateless w.r.t. time — there is no in-process scheduler that "knows" the next run. The frontend countdown needs a defined source of truth for next-run time before any code.
- **Missing info (concern 4)**: The replacement provider is never named in the dump ("API-уровень, который я хотел взять"). Cannot scope the swap without it.
- **Ambiguity (concern 2)**: "в каком моде отображается" is vague — could mean the AI-tab UI rendering mode or the data format handed to `analysis/`. Clarify scope of the spike before starting.
- **Out-of-scope check**: None of the four concerns conflict with CLAUDE.md rules outright, but concern 1 must respect: data fetched via `shared/clients/capital_com/`, cross-module access only via `api.py`, vertical-slice commits.

## Cross-cutting Notes

- Concerns 1, 2, and 3 are all frontend-touching — if the same person picks them up, consider sequencing them back-to-back to reuse frontend context, though they remain separate tickets per "one ticket = one session".
- Concerns 1 and 2 both center on ticker/candle data; the spike (2) should explicitly produce findings that feed the concern-1 grill (data location, current shape, whether AI module already stores history that the page could reuse).
- Concern 4 is the only non-frontend item and is fully independent — good candidate to hand off in isolation.
