# Project Rules (MANDATORY)

---

## 1. Workflow Discipline

- **Каждая новая задача начинается с `/clear`.** Никогда не работай поверх грязного контекста.
- **Любая нетривиальная задача начинается с `/grill-me`** для выравнивания понимания. Не переходи в имплементацию, пока не достигнут shared understanding.
- **Smart Zone budget**: если контекст >50% от лимита — сначала `/clear`, потом продолжаем.
- **Один тикет = один сеанс.** Не комбинируй несколько задач в одном чате.

## 2. Implementation Rules

- **TDD обязательна** для любой бизнес-логики: сначала падающий тест → имплементация → рефакторинг.
- **Vertical slices, не horizontal.** Каждый коммит должен пересекать все слои (схема + сервис + API + минимальный UI).
- **Deep modules.** Простой интерфейс снаружи, богатая логика внутри. Не плоди shallow wrappers.
- **Feedback loops после каждого изменения**: типы → линт → тесты. Не двигайся дальше при красном статусе.

## 3. Code Style (NON-NEGOTIABLE)

**Python (основной стек):**

- **Python**: type hints везде, `mypy --strict`, `ruff` для линта/формата, `pytest` для тестов
- **TypeScript**: strict mode, no `any`, prefer discriminated unions, `vitest`/`jest` для тестов
- **SQL миграции**: всегда reversible, никогда не редактируй существующую миграцию
- **Никогда** не используй `# type: ignore` или `// @ts-ignore` без комментария-обоснования
- Package manager: **uv** (НЕ poetry/pip)
- Type hints везде, `mypy --strict` чисто, `ruff` для линта/формата
- Используй builtin generics: `list[X]`, `dict[K, V]`, `X | None` (не `Optional[X]`, не `List[X]`)
- Все public API типизированы (signature, return)
- Никогда `except: pass` или `except Exception: pass` без логирования и обоснования
- DTO/Pydantic в API responses, никогда не возвращай domain models напрямую
- Async/await: используй `asyncio`/`anyio`, не смешивай с blocking I/O в hot paths
- SQLAlchemy 2.0: `Mapped[]`/`mapped_column()`, не legacy `Column`
- Миграции через Alembic. **Никогда** не редактируй применённую миграцию — пиши новую, на крайний случай, удали существующую
- Никаких PII в логах (имена, email, токены, диагнозы)

**TypeScript:**
- Strict mode, no `any` (используй `unknown` и narrow)
- No `// @ts-ignore` без inline reason comment
- Discriminated unions для state, не boolean флаги

**Universal:**
- Никаких magic numbers — используй named constants
- Никаких commented-out code blocks
- TODO/FIXME только с issue reference

## 4. Architecture Constraints

См. полную архитектуру в [`docs/architecture/`](../docs/architecture/) и решения в [`docs/adr/`](../docs/adr/).

**Modular monolith — обязательные правила:**

- **Module-first layout** — `src/<module>/{api,services,models,repo,adapters}.py`. Никакого layer-first (`src/models/`, `src/services/`). См. [ADR-0002](../docs/adr/0002-module-first-folder-layout.md).
- **Cross-module access — ТОЛЬКО через Protocol-based service API** (`src/<module>/api.py`). Никаких прямых импортов чужих `models/`, `repo/`, `services/`. Никакого SQL по чужим таблицам, даже из `dashboard/`. См. [ADR-0003](../docs/adr/0003-strict-module-api.md).
- **Все вызовы LLM идут через `analysis/`** — никакой другой модуль не импортирует OpenAI/Anthropic/Qwen клиент. См. [ADR-0013](../docs/adr/0013-llm-filter-fallback-chain.md), [ADR-0015](../docs/adr/0015-llm-cost-cap.md).
- **Multi-consumer external clients — в `src/shared/clients/<name>/`.** Низкоуровневый HTTP/auth/retries клиент живёт там, каждый бизнес-модуль импортирует его и публикует свой Protocol slice. Сейчас сюда попадает только Capital.com REST (consumed by `execution/`, `portfolio/`, `market/`). Single-consumer externals остаются bundle'ом в потребляющем модуле. См. [ADR-0019](../docs/adr/0019-shared-clients-for-multi-consumer-externals.md).
- **Capital.com SoT — только для account state.** Открытые позиции читаются через `execution.list_open_trades()` (rows from `trades` table where `status=FILLED AND closed_at IS NULL`). Нет таблицы `positions`. **Нет `portfolio.list_open()`** — `portfolio/` это money-only (`snapshot_account`, `sync_from_broker`). См. [ADR-0005](../docs/adr/0005-capital-com-as-sot.md), [ADR-0020](../docs/adr/0020-portfolio-money-only.md).
- **No `errors` table.** Errors → structured JSON logs в stdout. Критические — прямой вызов `notifier.alert(level, module, function, exc, context)` из точки возникновения. См. [ADR-0016](../docs/adr/0016-logs-only-observability.md).
- **Direct function calls, не event bus.** Orchestrator явно вызывает модули по очереди; cross-cutting reactions (notify, performance) — explicit calls внутри producer'а. См. [ADR-0004](../docs/adr/0004-direct-function-calls.md).
- **Идемпотентность через `UNIQUE` constraints**, не application-level locks. Каждый внешний effect (особенно `execution.execute`) использует FSM на статусе. См. [ADR-0011](../docs/adr/0011-per-step-transactions.md), [ADR-0012](../docs/adr/0012-client-side-order-idempotency.md).
- **Async stack throughout** — `asyncio` + `httpx.AsyncClient` + async SQLAlchemy + async Qdrant. Никаких sync HTTP клиентов в hot paths. См. [ADR-0014](../docs/adr/0014-async-stack.md).
- **External cron, не in-process scheduler.** CLI commands stateless относительно времени. См. [ADR-0010](../docs/adr/0010-two-entrypoints.md).
- **Demo only в v1.** Live trading требует двух env флагов одновременно (`CAPITAL_COM_MODE=live` AND `LIVE_TRADING_CONFIRMED=true`) и дополнительных safeguards. См. [ADR-0018](../docs/adr/0018-demo-only-execution.md).
- **Per-step DB transactions** — никаких chain-wide TX (LLM call внутри long TX = anti-pattern).

## 5. Documentation Hygiene

- PRD после merge → удалить или пометить `closed/`
- Skills и команды держим короткими (5-30 строк описания)
- Никаких "как мы обсуждали" в коде — комментарии должны читаться самостоятельно
- Engineering decisions фиксируем в ADR (`docs/adr/`), не в чате

## 6. Forbidden Actions

- ❌ Не модифицировать `.env`, `secrets/`, `credentials.*`
- ❌ Не делать `git push --force` без явного разрешения пользователя
- ❌ Не запускать миграции в production без явного разрешения пользователя
- ❌ Не скрывать ошибки через `try/except: pass` или `catch (e) {}`
- ❌ Не писать тесты с `expect(true).toBe(true)` или эквивалентом

## 7. When Uncertain

Если не уверен — **спроси, не угадывай**. Цена одного уточняющего вопроса в Smart Zone несравнимо меньше цены отката плохой имплементации в Dumb Zone.

## 8. Output Formatting (для документов и ответов)

При генерации документов, объяснений, и финальных ответов:

- Заголовки H1-H4, без H5-H6
- Code blocks с указанием языка: ` ```python `, ` ```bash `, ` ```sql `
- Таблицы для структурированных данных (когда применимо)
- Concise prose. Без воды, без "извините за длинный ответ"
- Без HTML (если не запрошено явно)
- Без emoji **в коде и технических документах** (в чат-сообщениях ОК умеренно)
- Bullet lists с минимум 1-2 предложениями на пункт, иначе используй prose
- Bold/italic только где смысловое выделение, не декорация


---