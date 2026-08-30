# SESSION_REVIEW — backend

## 2026-08-30 — consilium-claude-cli

Перевод трёх мест консилиума на транспорт через Claude Code CLI. Модератор,
правило агрегации, персистенс и живой стрим не тронуты: сменился только
транспорт места.

Тронуто файлов: 9 (2 new, 7 mod).

| Файл | | Что |
|---|---|---|
| `src/analysis/adapters/claude_cli.py` | new | место консилиума поверх `claude -p`: сессия на место, дельта транскрипта, разбор конверта `--output-format json` |
| `tests/unit/test_analysis_claude_cli_client.py` | new | 17 тестов: argv, сессия и `--resume`, дельта, structured output, пути отказа |
| `src/analysis/services.py` | mod | места строятся на каждый синтез, а не один раз на сервис — CLI-место держит сессию |
| `src/analysis/api.py` | mod | `analysis_service_cm` требует ключ OpenRouter только для HTTP-транспорта; для CLI проверяет бинарь в PATH |
| `src/shared/config.py` | mod | `consilium_provider`, `claude_cli_binary` |
| `src/orchestrator/services.py` | mod | проброс двух новых полей в тик |
| `src/news/services.py` | mod | снят ведущий символ `1` в первой строке — файл не парсился, поломка была в HEAD |
| `backend/Dockerfile` | mod | нативный бинарь Claude Code в runtime-стадию под `ARG INSTALL_CLAUDE_CLI` |
| `../docker-compose.yml` | mod | `CLAUDE_CODE_OAUTH_TOKEN` и переключатели консилиума в трёх сервисах |

### На что смотреть ревьюеру

Тесты этого слайса **не прогонялись**: корневой `conftest.py` поднимает
Postgres в testcontainers для любого теста, Docker на машине разработки был
выключен. `ruff` и `mypy --strict` чисты. Первый прогон тестов — в CI.

Три места, где легко ошибиться:

1. `services.py` строит места на каждый синтез. Если вернуть их обратно в
   `__init__`, CLI-сессия переживёт смену актива и разговор про золото утечёт
   в разговор про нефть.
2. `_delta` в адаптере режет промпт по общему префиксу с предыдущим. Правка
   формата в `moderator._chat_messages` тихо сведёт дельту к полному промпту:
   работать будет, стоить станет вдесятеро дороже.
3. `cost_usd` у CLI-места всегда ноль. Это намеренно: на подписке
   `total_cost_usd` — прейскурантная оценка, а не счёт, и запись её в
   `llm_calls` заблокировала бы дневной лимит, который защищает платные стадии
   OpenAI. Оценка сохранена в `raw_response`.


## 2026-08-30 — run11-01-epic-instrument-names

Промпты показывали LLM голые коды эпиков. `BTTUSD` читается как Bitcoin — так
новость про биткоин уехала в BitTorrent. Теперь каждый эпик в промпте идёт
вместе с именем инструмента от брокера: `BTTUSD (BitTorrent, CRYPTOCURRENCIES)`.
Идентификатором остаётся эпик: enum в JSON-схеме, строки БД и маршрутизация
сигналов не изменились, метка живёт только в тексте промпта.

| Файл | Статус | Что |
| --- | --- | --- |
| `alembic/versions/c1d2e3f4a5b6_epic_name_asset_class.py` | new | две nullable-колонки `name`, `asset_class` |
| `src/analysis/instruments.py` | new | `format_instrument_label` / `describe_assets` |
| `src/shared/clients/capital_com/models.py` | mod | колонки `name`, `asset_class` |
| `src/shared/clients/capital_com/schemas.py` | mod | `EpicRow` вместо кортежа `(epic, tradeable)` |
| `src/shared/clients/capital_com/client.py` | mod | `get_all_epics` читает `instrumentName`/`instrumentType` |
| `src/shared/clients/capital_com/epics.py` | mod | `on_conflict_do_update` по name/asset_class |
| `src/shared/clients/capital_com/api.py` | mod | `EpicDTO` отдаёт name/asset_class |
| `src/analysis/adapters/openai.py` | mod | метки в промптах фильтра, классификатора и генератора keyword |
| `src/analysis/consilium/moderator.py` | mod | `asset_label` в контексте мест |
| `src/analysis/services.py` | mod | проброс меток в три стадии |
| `src/analysis/api.py` | mod | `get_instrument_labels`, метка в suggest-keywords |
| `src/orchestrator/services.py` | mod | чтение меток раз в тик |
| `frontend/src/api/epics.ts` | mod | поля name/asset_class в типе Epic |
| `frontend/src/pages/EpicsPage.tsx` | mod | имя в строке списка и в поиске |
| `tests/unit/test_instrument_names_in_prompts.py` | new | метки доходят до четырёх промптов, enum остаётся на эпиках |
| `tests/integration/test_epics_name_upsert.py` | new | refresh дописывает имя существующей строке, не трогая курирование |

### На что смотреть ревьюеру

Тесты **не прогонялись**: Docker на машине был выключен, а корневой
`conftest.py` поднимает Postgres в testcontainers для любого теста, включая
unit. `ruff`, `mypy --strict` и `tsc --noEmit` чисты; логика промптов проверена
прямым вызовом `_build_classifier_system_prompt` / `_render_context`.

Два места, где легко ошибиться:

1. `on_conflict_do_update` в `epics.py` обновляет ровно `name` и `asset_class`.
   Добавить в `set_` `tradeable` — и ночной refresh погасит всё курирование
   на дашборде.
2. Метка нигде не должна попасть в enum JSON-схемы или в `Classification.asset`.
   Если модель начнёт возвращать `BTTUSD (BitTorrent, ...)`, guard на
   `raw_asset not in assets` отбросит вердикт молча.
