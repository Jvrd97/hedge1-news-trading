# Project Rules (MANDATORY)

---

## 1. Workflow Discipline

- **Каждая новая задача начинается с `/clear`.** Никогда не работай поверх грязного контекста.
- **Любая нетривиальная задача начинается с `/grill-me`** для выравнивания понимания. Не переходи в имплементацию, пока не достигнут shared understanding.
- **Smart Zone budget**: если контекст >50% от лимита — сначала `/clear`, потом продолжаем.
- **Один тикет = один сеанс.** Не комбинируй несколько задач в одном чате.
- **Lifecycle тикетов (PRD / ADR / concern / triage-item).** Папки: `backlog → in-work → done | rejected`. Когда берёшь айтем из `backlog/` в работу (grill, имплементация) — сразу `mv` его в `in-work/` соответствующего типа. По завершении — `mv` в `done/`. Если по ходу выяснилось, что айтем не нужен или неверен — проставь в frontmatter `status: rejected`, допиши в тело секцию `## Rejected (YYYY-MM-DD)` с причиной, затем `mv` в `rejected/`. `issues/` в `.gitignore` — это обычный `mv`, не `git mv`; переносы не коммитим. Целевую папку создавай, если её нет. Имя папки `in-work` (с дефисом) едино для всех типов.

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

- **User-specific data → PostgreSQL/Redis** (keyed by user_id), никогда не в RAG
- **Shared knowledge → vector store (Milvus)**, никогда не в реляционную БД
- **LLM orchestration изолирована** в отдельном слое (LangChain), не размазана по сервисам
- **Никаких прямых вызовов LLM из бизнес-сервисов** — всегда через orchestration layer

## 5. Documentation Hygiene

- PRD после merge → удалить или пометить `closed/`
- Skills и команды держим короткими (5-30 строк описания)
- Никаких "как мы обсуждали" в коде — комментарии должны читаться самостоятельно
- Engineering decisions фиксируем в ADR (`docs/<PHASE-NN>/ADRs/<status>/` для фазовых, `docs/GENERAL/ADRs/<status>/` для кросс-фазовых), не в чате. Активная фаза — из `docs/ROADMAP/STATUS.md`. `<status>` = lifecycle-папка (`backlog/in-work/in-review/done/rejected`) и равна полю `status:` во frontmatter. Шаблон: `docs/GENERAL/how-to/adr-template.md`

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

- **Язык документации — русский.** Все читаемые артефакты пишем на русском: ADR, PRD, concern, арх-доки (`docs/`), design-доки, questions. Код — без изменений: идентификаторы И комментарии остаются на английском (интерфейсные контракты, тулинг). Commit/PR — conventional-commits (англ. префиксы типа `feat(...)`), тело сообщения можно на русском. Каноничные заголовки ADR (`Status`/`Context`/`Decision`/`Consequences`/`Related`) оставляем на английском как структурную схему, прозу внутри — на русском. (Действует с 2026-06-05; пока вся команда русскоязычна.)
- Заголовки H1-H4, без H5-H6
- Code blocks с указанием языка: ` ```python `, ` ```bash `, ` ```sql `
- Таблицы для структурированных данных (когда применимо)
- Concise prose. Без воды, без "извините за длинный ответ"
- Без HTML (если не запрошено явно)
- Без emoji **в коде и технических документах** (в чат-сообщениях ОК умеренно)
- Bullet lists с минимум 1-2 предложениями на пункт, иначе используй prose
- Bold/italic только где смысловое выделение, не декорация

## 9. Review Tracking (MANDATORY)

Каждая Claude-сессия завершается code-review. Чтобы review был адресным, по ходу сессии помечаем артефакты.

- **Per-file маркер.** В каждый созданный или изменённый файл с кодом добавляем однострочный header вверху (под shebang/`from __future__`, если есть):

  ```python
  # [review:need-review] <ticket-id>
  # summary: <одна строка — что файл делает / что изменено>
  ```

  Лидер комментария зависит от языка (`#` для Python/SQL/YAML/bash, `//` для TS) — грепается bracket-токен `[review:need-review]`, не сам комментарий. После прохождения code-review статус вручную меняется на `[review:approved]`. Маркер ставим **только в файлы кода**, не в `.md`/`.json`/миграции-генераторы без логики.
- **Per-session summary.** В конце сессии дописываем секцию в `backend/services/<svc>/SESSION_REVIEW.md` (создаём, если нет): дата, ticket-id, сколько файлов тронуто и их список с пометкой `new`/`mod`. Это вход для ревьюера.
- **Счётчик.** `bashs/review-status.sh` сканирует репозиторий и выводит, сколько файлов `need-review` против `approved` (exit-code ≠ 0, пока есть незакрытые). Запускать перед коммитом/пушем.
- Статусы: `need-review` (синоним «not-approved», ставится по умолчанию) → `approved` (после code-review).


---