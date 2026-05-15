# PRD: Article Content Parsing — full-text enrichment for LLM analysis

**Status**: Draft
**Date**: 2026-05-14
**Source**: `/grill-me` session, 2026-05-14 (short grill, 6 branches)
**Related**: ADR-0002 (module-first layout), ADR-0003 (strict module API), ADR-0014 (async stack), ADR-0016 (logs-only observability)

## Problem Statement

GDELT returns only `url`, `title`, and `domain` — no article body. The `news.snippet` column is hardcoded to `""` by the GDELT adapter. As a result both LLM stages of the hourly chain judge news on the headline alone: Qwen relevance filtering and GPT-4o signal generation each see a title and an empty snippet, nothing more. This is the single biggest quality ceiling on the pipeline — the models cannot reason about content they never receive. Adding a richer news *source* (e.g. Currents API, which exposes a `description`) was considered, but a description is still not the full article; the real lever is fetching and parsing the article page itself, independent of which source produced the link.

## Solution

Add a dedicated article-parsing module that, given a news URL, fetches the page and extracts the full article text using `trafilatura`. The parse step runs **after** the Qwen relevance filter passes and **before** the GPT-4o call, so only Qwen-survivors (units to dozens per run) are parsed rather than every GDELT article (up to 250 per run) — this bounds latency and GPT-4o input-token cost. The extracted text is stored in a new nullable `news.content` column (additive migration `0010`, following the `0008`/`0009` pattern). When a page cannot be parsed — paywall, `403`, JS-only page, garbage — the article still proceeds to GPT-4o on its title alone (zero regression vs today), and the parse outcome (`parsed` / `failed` / `paywalled`) is logged so the real-world success rate is measurable. GDELT stays as the link source; Currents API is not adopted.

## User Stories

- As a solo dev, I want a dedicated article-parsing module (module-first layout per ADR-0002, accessed only through its `api.py` Protocol per ADR-0003) so that "fetch a URL and extract its article text" is one well-bounded responsibility with a clean interface, not logic smeared into `news/` or `analysis/`.
- As a solo dev, I want the parsing module to take a URL, fetch the page over `httpx.AsyncClient` with a per-fetch timeout, and run `trafilatura` extraction, returning either the extracted full text or a typed "could not parse" outcome — so callers get article text or an explicit failure, never a half-result.
- As a solo dev, I want `trafilatura` as the extraction library (it strips navigation/boilerplate and handles most layouts, and is actively maintained) rather than `newspaper3k` or hand-rolled BeautifulSoup.
- As a solo dev, I want `trafilatura`'s synchronous extraction run without blocking the async event loop (e.g. `asyncio.to_thread`), consistent with the async-stack ADR-0014.
- As a solo dev, I want a new nullable `content TEXT` column on the `news` table, added in one reversible migration `0010` that revises the current head and never edits an applied migration — all existing `news` rows stay valid post-upgrade with `content` NULL.
- As a solo dev, I want `content IS NULL` to be the canonical "no full text" marker — it covers both not-yet-parsed rows and parse failures — so the analysis path has one simple rule: use `content` if present, else fall back to `title`.
- As a solo dev, I want the parse step to run only on articles that passed the Qwen relevance filter, after Qwen and before the GPT-4o call, so that parsing cost (HTTP fetches + GPT-4o input tokens for full text) is spent only on news already judged relevant, not on all ~250 GDELT articles per run.
- As a solo dev, I want GPT-4o to analyze `news.content` when it is present and fall back to `title` when it is NULL, so that a parse failure degrades gracefully to today's behaviour instead of dropping the article.
- As a solo dev, I want every parse attempt to emit a log line recording the outcome — `parsed` / `failed` / `paywalled` — so that I can see from the logs what fraction of Qwen-survivors actually yield full text and judge whether the module is paying off (ADR-0016: logs-only observability).
- As a solo dev, I want GDELT to remain the link source unchanged — the parsing module enriches whatever URLs GDELT provides — so this change adds a capability without touching the ingestion path.

## Acceptance Criteria

- [ ] A dedicated article-parsing module exists in module-first layout; other modules reach it only through its `api.py` (Protocol + `__all__`), never importing its internals (ADR-0003)
- [ ] The module's parse entry point takes a URL and returns either extracted full text or a typed non-success outcome (`failed` / `paywalled`); it never raises into the caller for an ordinary unreachable/blocked page
- [ ] Page fetching uses `httpx.AsyncClient` with a per-fetch timeout; `trafilatura` extraction runs off the event loop (no blocking call in the async hot path)
- [ ] Migration `0010` applies and downgrades cleanly; adds `content TEXT NULL` to `news`; migrations `0003` (news) and earlier applied migrations are untouched
- [ ] Existing pre-migration `news` rows remain valid after upgrade with `content` NULL
- [ ] During the hourly chain, the parse step runs only for articles that passed the Qwen relevance filter — articles Qwen rejects are never fetched/parsed
- [ ] On a successful parse, the article's `news.content` is populated with the extracted full text; GPT-4o receives that text
- [ ] On a failed/paywalled parse, `news.content` stays NULL and the article still reaches GPT-4o using its `title` (no regression vs current title-only behaviour)
- [ ] Each parse attempt emits a log line with the outcome (`parsed` / `failed` / `paywalled`) and the URL/domain — no PII concerns, a news URL is public (ADR-0016)
- [ ] GDELT ingestion is unchanged — no new source added, GDELT still provides the links
- [ ] `cd backend && uv run pytest -q` — all tests green (TDD: failing test → impl → refactor for the parser + the parse-after-Qwen wiring + the title fallback)
- [ ] `cd backend && uv run mypy --strict src/` — clean
- [ ] `cd backend && uv run ruff check src/ tests/` — clean
- [ ] No new `# type: ignore` without an inline justification comment

## Out of Scope

- **Bot-protection bypass system** — a smarter layer that raises the parse success rate: an AI/heuristic step that gets past bot protection, accumulation of per-domain success/failure statistics, and per-site "unlockers" tuned to specific domains. This is a separate module on top of the basic parser, with its own `/grill-me` session and its own PRD. This PRD ships only the basic fetch-and-extract path.
- **Currents API integration** — adding Currents (or any second source) for richer source-side metadata or higher volume was considered and deferred; full-text parsing raises quality independent of source, and GDELT stays as the link provider.
- **Replacing GDELT** — GDELT remains the ingestion source.
- **Qwen filtering on full text** — Qwen continues to filter on the headline only; parsing all ~250 GDELT articles just to feed Qwen was rejected on cost/latency grounds. A relevant article with a vague headline can be dropped before it is ever parsed — accepted limitation, tune the Qwen prompt later if it bites.
- **Frontend changes** — surfacing `content` or parse status in the dashboard was not part of this grill.

## Notes / Risks

- **Module name / exact boundary is the one unresolved detail.** The grill settled that the parser is a separate module (not logic inside `news/`); the concrete module name and confirmation that it is its own bounded context vs. a `news/` sub-adapter should be pinned at implementation start. Everything else in this PRD is module-name-agnostic.
- **Parse success rate is unknown and likely biased against the best sources.** Reuters, Bloomberg, WSJ, FT — the financially valuable domains — heavily paywall and block scrapers, and GDELT returns URLs from all domains. A meaningful fraction of Qwen-survivors will return `403` / paywall stubs / JS-only pages. The title fallback makes this safe, and the parse-outcome logging exists precisely to *measure* the success rate — if it is low, the out-of-scope bot-protection module is where the real unlock lives.
- **Cost.** Even parsing only Qwen-survivors, full article text multiplies GPT-4o input tokens versus title-only. The existing `daily_llm_budget_usd` cap still applies and protects the run; watch actual cost after rollout.
- **Latency.** Fetching N external pages per run adds wall-clock time to the hourly chain; the per-fetch timeout bounds the worst case, and parsing only Qwen-survivors keeps N small.
- **Pipeline wiring.** The parse step sits between the Qwen filter and the GPT-4o call, which today both live inside `analysis.score_and_analyze` (`_run_qwen` → `_run_gpt`). Whether `analysis/` calls the parsing module's `api.py` between those two steps, or the orchestrator coordinates it, is an implementation-wiring decision to settle during build — the grilled requirement is only the *ordering* (after Qwen, before GPT) and the *fallback* (title when `content` is NULL).
