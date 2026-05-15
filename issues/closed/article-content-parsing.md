# Article content parsing — `parsing` module, fetch + trafilatura, wired after Qwen

**Type**: AFK
**Blocked by**: none
**Estimated**: L (1-2 days)
**Source**: `issues/PRD-article-content-parsing.md` (single slice — whole PRD)

Adds a dedicated `parsing` module (module-first per ADR-0002, reached only through its `api.py` Protocol per ADR-0003) that takes a news URL, fetches the page over `httpx.AsyncClient` with a per-fetch timeout, and runs `trafilatura` extraction off the event loop (`asyncio.to_thread`, ADR-0014) — returning either the extracted full text or a typed `failed` / `paywalled` outcome, never a half-result and never raising for an ordinary blocked page. A new nullable `news.content` column (migration `0013_news_content`, revising the current head `0012_trades_active_unique`) stores the text. `analysis.score_and_analyze` calls the parser **between** `_run_qwen` and `_run_gpt` — only Qwen-survivors are fetched — persists a successful parse via `news.api` (the sanctioned cross-module write), and GPT-4o then analyzes `news.content` when present, falling back to `title` when NULL (zero regression vs today's title-only behaviour). Every parse attempt logs its outcome so the real-world success rate is measurable (ADR-0016).

After this slice: run the hourly chain → Qwen-relevant articles get their pages fetched and parsed → `news.content` populated on success → GPT-4o reasons over full text → logs show the `parsed` / `failed` / `paywalled` mix. GDELT ingestion is untouched.

**AFK**: module name (`parsing`) and wiring (`analysis/` calls the parser between `_run_qwen` and `_run_gpt`) are both resolved — no open design decisions. `trafilatura` is a library, not a service: no new external creds, no API keys. Note the PRD says "migration 0010" — stale; `0010`–`0012` already exist, so the new migration revises head `0012_trades_active_unique` as `0013_news_content`.

## Vertical Slice Layers

- [ ] **Dependency**: `cd backend && uv add trafilatura` — adds `trafilatura` to `pyproject.toml` / `uv.lock`.
- [ ] **Schema**: migration `0013_news_content` — `down_revision = "0012_trades_active_unique"`; `upgrade` adds `content TEXT NULL` to `news`; `downgrade` drops it. Never edits an applied migration.
- [ ] **Model**: `news/models.py::News` — `content: Mapped[str | None] = mapped_column(Text, nullable=True)`.
- [ ] **Module — `parsing/`** (new, module-first layout):
  - `parsing/services.py` — `ArticleParserImpl.parse(url) -> ParseResult`: `httpx.AsyncClient` GET with a per-fetch timeout → `await asyncio.to_thread(trafilatura.extract, html)` → returns extracted text on success, a typed `failed` / `paywalled` outcome otherwise. Never raises into the caller for an unreachable/blocked page (`403` / timeout / connection error → `failed` or `paywalled`; empty/garbage extraction → `failed`). Emits one `logger.info` per attempt with outcome + URL/domain.
  - `parsing/api.py` — `ArticleParser` Protocol + `ParseResult` (typed discriminated outcome: extracted text **or** `failed` / `paywalled`) + a `parsing_service_cm` (or equivalent wiring fn) taking `http: httpx.AsyncClient` and `fetch_timeout`. Exposed via `__all__`. No DB access in this module — it is pure "URL → text".
  - `parsing/adapters/` only if a fetch adapter genuinely earns its keep; otherwise keep httpx + trafilatura inside `services.py` (deep module, no shallow wrappers).
- [ ] **API (module)**: `news/api.py` — `set_news_content(session, news_id, content) -> None`: the sanctioned cross-module write so `analysis/` never touches the `news` table directly (ADR-0003).
- [ ] **Config**: `shared/config.py` — `parsing_fetch_timeout_seconds` setting (named constant, no magic number).
- [ ] **Service (wiring)**: `analysis/services.py` —
  - `AnalysisServiceImpl` accepts/holds an `ArticleParser` (built from the existing `http` client + the timeout setting).
  - `score_and_analyze`: after `_run_qwen` returns True and before `_run_gpt`, call `parser.parse(news.url)`; on a parsed result call `news.api.set_news_content(...)` and set `news.content`; on `failed` / `paywalled` leave `content` NULL. Articles Qwen rejects are never fetched.
  - `_run_gpt` passes `news.content or news.title` as the article body to the OpenAI adapter — content when present, title fallback when NULL.
- [ ] **Adapter**: `analysis/adapters/openai.py` — `generate_signal` consumes the article body (full `content` or `title` fallback) instead of the always-empty `snippet`.
- [ ] **API (module)**: `analysis/api.py` — `analysis_service_cm` accepts `fetch_timeout` and forwards it into `AnalysisServiceImpl`.
- [ ] **Service (orchestrator)**: `orchestrator/services.py::run_hourly_chain` — pass `fetch_timeout=settings.parsing_fetch_timeout_seconds` into the `analysis_service_cm(...)` call. One-line change; ingestion path untouched.
- [ ] **Tests** (TDD: failing test → impl → refactor):
  - Unit/integration `test_article_parser.py` (respx): good HTML → parsed text; `403` → `paywalled`/`failed`; paywall stub / JS-only / empty body → `failed`; timeout / connection error → `failed`, never raises; assert `trafilatura.extract` runs via `to_thread` (no blocking call in the async path).
  - Integration: parse step runs **only** on Qwen-survivors — a Qwen-rejected article triggers no HTTP fetch (respx assert-not-called).
  - Integration: successful parse → `news.content` populated → GPT receives the full text.
  - Integration: failed/paywalled parse → `news.content` stays NULL → GPT receives `title` (no regression).
  - Integration: migration `0013` upgrades and downgrades cleanly; a pre-migration `news` row stays valid with `content` NULL.
  - Integration: full `orchestrator.run_hourly_chain` still green (testcontainers + respx GDELT/Ollama/OpenAI + parser HTTP).

## Module Map Impact

**New — backend**:
- `backend/src/parsing/__init__.py`
- `backend/src/parsing/services.py` — `ArticleParserImpl`
- `backend/src/parsing/api.py` — `ArticleParser` Protocol, `ParseResult`, wiring cm
- `backend/alembic/versions/0013_news_content.py`
- `backend/tests/integration/test_article_parser.py`
- `backend/tests/integration/test_parse_after_qwen.py` (parse-only-Qwen-survivors + content/title fallback)
- `backend/tests/integration/test_migration_0013_news_content.py`

**Modified — backend**:
- `backend/pyproject.toml` / `backend/uv.lock` — `trafilatura` dependency
- `backend/src/news/models.py` — `content` column
- `backend/src/news/api.py` — `set_news_content`
- `backend/src/shared/config.py` — `parsing_fetch_timeout_seconds`
- `backend/src/analysis/services.py` — parser wiring between `_run_qwen` and `_run_gpt`; `_run_gpt` body = `content or title`
- `backend/src/analysis/adapters/openai.py` — `generate_signal` consumes article body
- `backend/src/analysis/api.py` — `analysis_service_cm` accepts/forwards `fetch_timeout`
- `backend/src/orchestrator/services.py` — pass `fetch_timeout` into `analysis_service_cm`
- `backend/tests/integration/test_run_hourly_chain*.py` — extend for the parse step

**Test boundary**:
- Around `parsing.ArticleParserImpl.parse` (respx for the page fetch, no DB).
- Around `analysis.score_and_analyze` (testcontainers Postgres + respx Ollama/OpenAI/page) — assert fetch only for Qwen-survivors, content/title fallback.
- Around `orchestrator.run_hourly_chain` (testcontainers + respx all externals) — full chain green.

## Acceptance

- [ ] `parsing` module exists in module-first layout; other modules import only from `parsing/api.py` (Protocol + `__all__`), never its internals (ADR-0003).
- [ ] `parse` takes a URL and returns either extracted full text or a typed `failed` / `paywalled` outcome; it never raises into the caller for an ordinary unreachable/blocked page.
- [ ] Page fetching uses `httpx.AsyncClient` with a per-fetch timeout; `trafilatura` extraction runs off the event loop (no blocking call in the async hot path).
- [ ] Migration `0013_news_content` applies and downgrades cleanly; adds `content TEXT NULL` to `news`; revises head `0012_trades_active_unique`; no applied migration is edited.
- [ ] Pre-migration `news` rows remain valid after upgrade with `content` NULL.
- [ ] During the hourly chain the parse step runs only for Qwen-relevance survivors — Qwen-rejected articles are never fetched/parsed.
- [ ] Successful parse → `news.content` populated with extracted full text → GPT-4o receives that text.
- [ ] Failed/paywalled parse → `news.content` stays NULL → article still reaches GPT-4o on its `title` (no regression vs current title-only behaviour).
- [ ] Each parse attempt emits a log line with outcome (`parsed` / `failed` / `paywalled`) and URL/domain (ADR-0016).
- [ ] GDELT ingestion is unchanged — no new source, GDELT still provides the links.
- [ ] `cd backend && uv run pytest -q` — green; `uv run mypy --strict src/` — clean; `uv run ruff check src/ tests/` — clean.
- [ ] No new `# type: ignore` without an inline justification comment.

## Out of Scope (for this slice)

- **Bot-protection bypass system** — AI/heuristic unlockers, per-domain success stats, per-site tuning. Separate module on top of this one, its own `/grill-me` + PRD.
- **Currents API integration** / **replacing GDELT** — GDELT stays the sole link source.
- **Qwen filtering on full text** — Qwen continues to filter on the headline only; a relevant article with a vague headline can be dropped before it is ever parsed (accepted limitation).
- **Frontend changes** — surfacing `content` or parse status in the dashboard is not in this slice.

## Notes / Risks

- **Parse success rate is unknown and biased against the best sources.** Reuters/Bloomberg/WSJ/FT heavily paywall and block scrapers; a meaningful fraction of Qwen-survivors will return `403` / paywall stubs / JS-only pages. The title fallback makes this safe; the parse-outcome logging exists precisely to *measure* the rate — if low, the out-of-scope bot-protection module is where the real unlock lives.
- **Cost.** Full article text multiplies GPT-4o input tokens vs title-only even when parsing only Qwen-survivors. The existing `daily_llm_budget_usd` cap still protects the run; watch actual cost after rollout.
- **Latency.** Fetching N external pages per run adds wall-clock time; the per-fetch timeout (`parsing_fetch_timeout_seconds`) bounds the worst case, and parsing only Qwen-survivors keeps N small (units to dozens, not ~250).
- **Wiring choice — resolved.** `analysis/` calls `parsing/api.py` between `_run_qwen` and `_run_gpt` (rather than the orchestrator coordinating it), keeping the Qwen→parse→GPT ordering invariant in the one place the Qwen→GPT sequence already lives. The grilled requirements (ordering: after Qwen, before GPT; fallback: title when `content` is NULL) are met either way.
