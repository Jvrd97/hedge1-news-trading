# news-fetch hardening — idempotent save_to_db, log noise, serial-fetch perf

**Type**: AFK
**Blocked by**: nothing
**Estimated**: S (1 file core fix + small log fix; perf is bonus)
**Source**: chat 2026-05-15 — production logs показали `UniqueViolationError` падающий `/api/news/fetch` после 41с

## Problem

Три связанные проблемы в `backend/src/news/adapters/current_api.py` + `backend/src/analysis/adapters/qwen.py`. Все вылезли на проде после commit `2be5076`.

### 1. `save_to_db` падает на дубликатах URL — `UniqueViolationError`

Лог:
```
POST /api/news/fetch  duration_ms=41713  ERROR
sqlalchemy.exc.IntegrityError: duplicate key value violates unique constraint "uq_news_url_hash"
DETAIL: Key (url_hash)=(c881288...) already exists.
```

Корень в `current_api.py:save_to_db`:

- Дедуп-чек на строках 87–92 проверяет `News.uuid_from_elements` (= `sha256(title|published|url)`).
- А падающий constraint — `uq_news_url_hash` на колонке `url_hash` (= `sha256(url)`).
- Если два item-а имеют **одинаковый url, но разный title/published** (синдикация, суффиксы типа *«— The Korea Times»*, наложение oil/gold keyword-search-ей), uuid отличаются → дедуп-чек проходит → `url_hash` коллизия на коммите.

Плюс два усугубляющих фактора:
- **Within-batch дубли не ловятся**: чек делает `SELECT`, но более ранние items в том же batch — это `session.add`-нутые, не закоммиченные, query их не видит.
- **Concurrency**: `/api/news/fetch` не под advisory lock, а `run_hourly_chain`'s Phase 1 тоже зовёт `fetch_and_store_capi`. Concurrent insert → race.

ADR-0011/0012 (идемпотентность через UNIQUE constraints, не application-level locks) — текущий per-item `SELECT`-then-`add` ровно тот antipattern, который ADR запрещает.

### 2. Qwen warning лог пустой

```
WARNING src.analysis.adapters.qwen — qwen unavailable — fail-closed:
```

В `qwen.py:75` — `logger.warning("qwen unavailable — fail-closed: %s", exc)`. `%s` на exception без message (e.g. `httpx.ConnectError()`) даёт пустую строку. Не видно *почему* qwen down (connection refused? timeout? wrong port?).

### 3. `save_to_db` сериально фетчит full-text per item

41 секунда на запрос — почти всё это `NewsParser().fetch(url)` per item, последовательно. Даже для items, которые потом будут пропущены как duplicate. Фетч происходит **до** дедуп-чека.

## Desired behaviour

### 1. Idempotent bulk insert

Заменить per-item `SELECT`-then-`add` на единственный `INSERT … ON CONFLICT DO NOTHING`:

```python
from sqlalchemy.dialects.postgresql import insert as pg_insert

# build rows as dicts, dedupe within-batch by url_hash + uuid in Python
# (PG INSERT с дублями внутри одного statement тоже неприятно работает)
await session.execute(pg_insert(News).on_conflict_do_nothing(), rows)
await session.commit()
```

`on_conflict_do_nothing()` без `index_elements` ловит конфликты на любом unique constraint — и `uq_news_url_hash`, и uuid'овый. Атомарно и для within-batch, и для concurrency race.

### 2. Use `%r`, не `%s`, на exception

```python
logger.warning("qwen unavailable — fail-closed: %r", exc)
```

`%r` даёт `ConnectError('All connection attempts failed')` — тип виден даже когда message пустой.

### 3. (Bonus) Skip fetch для known dups

Сделать дедуп ДО `parser.fetch`:
- Pre-query existing url_hash'ы из batch одним `SELECT url_hash FROM news WHERE url_hash IN (...)`.
- Фетч full-text только для тех, кого нет.
- Дальше всё равно ON CONFLICT — на случай гонки.

Драматически уменьшает 41с time, особенно когда большинство news — дубли (как сейчас в логах).

## Open design decisions

1. **Bonus pre-query — делаем сейчас или отдельным тикетом?** Crash-фикс (1+2) очень мал, perf-фикс (3) добавляет уровень сложности. Можно зарезать только 1+2 минимально — функция сразу станет idempotent, перформанс остаётся плохим.
2. **Конкурентность с Phase 1.** `/api/news/fetch` всё ещё не под advisory lock. ON CONFLICT решает корректность, но два конкурентных fetch-а тратят два API-quota. Делать lock в новом тикете или согласиться с двойным расходом? (Currents API quota — отдельная история.)

## Where the code lives

- `backend/src/news/adapters/current_api.py` → `save_to_db`, `CurrentApiClient`
- `backend/src/analysis/adapters/qwen.py:75` → log line
- `backend/src/news/parser.py` → `NewsParser.fetch` (трогать не надо)

## Acceptance

- [ ] `POST /api/news/fetch` не падает на дубликатах ни within-batch, ни при concurrent run-hourly-chain.
- [ ] `qwen unavailable` warning несёт тип/сообщение exception'а (видно `ConnectError`, `TimeoutException`, etc.).
- [ ] Existing tests `test_news_pipeline.py` / `test_news_fetch_endpoint.py` зелёные.
- [ ] Новый тест: `save_to_db` с within-batch дублями — обе строки видны в БД ровно по одному разу.
- [ ] (Bonus, если делаем 3) `save_to_db` для batch'а из 50 дублей завершается < 1 сек (vs нынешние 40+).
