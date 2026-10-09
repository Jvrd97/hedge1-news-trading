# SESSION_REVIEW — backend

## 2026-08-31 — selfreview-04

Три последние группы метрик — надёжность, торговый результат, поведение мест
консилиума — и разбивка двух разросшихся файлов, сделанная отдельным коммитом
до них. Схема и API не тронуты: группы приезжают ключами в существующем
`system_reports.metrics` (JSONB). Набор из PRD закрыт: девять групп.

Коммитов два и порядок важен. Первый — чистый рефакторинг под зелёными
тестами: `reports/metrics.py` (1153 строки, шесть групп) стал пакетом по модулю
на группу, `ReportsPage.tsx` (756 строк) — страницей плюс компонент на блок.
Публичный интерфейс сохранён целиком: `__init__.py` реэкспортирует прежние
имена, ни один импорт у вызывающих не правился. Второй коммит — TDD по трём
новым группам поверх уже разложенного кода.

Тронуто файлов: 32 (28 new, 3 mod, 1 deleted).

| Файл | | Что |
|---|---|---|
| `src/reports/metrics.py` | deleted | заменён пакетом; поведение перенесено дословно |
| `src/reports/metrics/__init__.py` | new | фасад пакета: docstring про все девять групп и реэкспорт прежней поверхности через `__all__` |
| `src/reports/metrics/common.py` | new | правила, которые ни одна группа не вправе трактовать по-своему: полуоткрытый период, доля от ничего, деньги в масштабе ledger |
| `src/reports/metrics/{funnel,refusals,divergence,duplicates,cost,speed}.py` | new | шесть прежних групп, по модулю на каждую — перенос без правок логики |
| `src/reports/metrics/collector.py` | new | `ReportMetrics` и `collect_metrics`: один проход по периоду, единственная точка входа |
| `src/reports/metrics/reliability.py` | new | прогоны и сделки по статусам, текст ошибки у каждого падения, интенты без строки `trades` |
| `src/reports/metrics/trading.py` | new | win rate, реализованный P&L, время в позиции, разбивка выходов TP/SL/иное; `has_data: false` при нуле закрытых |
| `src/reports/metrics/seats.py` | new | вето, уступки и распределение confidence по местам; уступка ищется регуляркой внутри Postgres |
| `tests/integration/test_reports_metrics_reliability.py` | new | 8 тестов: статусы прогонов, причина брокера, `unrecorded` у отказа без причины, интент без сделки, пустой период |
| `tests/integration/test_reports_metrics_trading.py` | new | 10 тестов: лонг и шорт, убыток, закрытие в ноль, разбивка выходов, время удержания, ноль закрытых сделок, срез по `closed_at` |
| `tests/integration/test_reports_metrics_seats.py` | new | 9 тестов: вердикты и вето по местам, уступка с обеих сторон правила, оба направления, молчащее место, корзины confidence, пустой период |
| `tests/integration/_reports_seed.py` | mod | `insert_turn`; у прогона появилась `error`, у вердикта — `direction`/`confidence`, у сделки — цены строкой, `closed_price` и `failure_reason` |
| `frontend/src/components/reports/*.tsx`, `format.ts` | new | двенадцать файлов: шесть прежних блоков, три новых, деталь отчёта, форматтеры и заглушка «собран раньше, чем появилась группа» |
| `frontend/src/pages/ReportsPage.tsx` | mod | осталась сборка отчёта, список и раскладка — 756 строк стали 258 |
| `frontend/src/api/reports.ts` | mod | типы трёх групп, объявлены необязательными: старые отчёты их не несут |
| `docs/adr/0028-reliability-trading-and-seat-metrics.md` | new | три решения: обрезка причины до группировки, срез торгового раздела по `closed_at`, определение уступки |

### На что смотреть ревьюеру

**Торговый раздел режется по `closed_at` — единственное исключение в отчёте.**
Везде остальное период режется по `created_at` (ADR-0026). Результат
принадлежит периоду, в котором он реализован, иначе уже записанный отчёт за
вторник расходился бы с пересчётом того же окна в четверг. Складывать эту
группу с остальными по одному признаку периода нельзя.

**Уступка места — эвристика по тексту и завышает счёт.** Правило: в рамках
одного синтеза собственные ходы места называют ровно одно торгуемое направление
(заглавными — это словарь протокола, а не английский глагол `buy`), а
финальный вердикт — не оно. Считается написанное, а не подразумеваемое:
«случай для BUY слабый» попадёт в счётчик наравне с «я за BUY». Число читается
как оценка сверху, и интерфейс говорит это под таблицей. Тесты закрывают
правило с обеих сторон — что считается и что намеренно нет.

**Причина отказа обрезается в SQL до группировки**, `MAX_REASON_CHARS = 200`.
Обратный порядок склеил бы две разные причины в одну строку таблицы. Цена:
длинные сообщения брокера, отличающиеся только хвостом, схлопнутся.

**`failure_reason IS NULL` — именованная корзина `unrecorded`.** Это прямой
ответ на «один `failed` из трёх без объяснения»: отчёт теперь либо показывает
текст брокера, либо говорит словами, что исполнитель причину не записал.
Пустая ячейка читалась бы как ошибка отрисовки.

**Пустой торговый раздел проверен тестом.** Закрытых сделок ноль — это текущее
состояние системы, а не крайний случай. `has_data: false`, все доли `None`,
интерфейс пишет «нет данных» вместо таблицы нулей.

`ruff check src tests` и `mypy --strict src` чисты, фронтовые `tsc --noEmit` и
`oxlint` тоже. Новых тестов 27, все зелёные; вся сюита — 500 passed. Падений
48 — те же самые, что и на входе (`AnalysisServiceImpl.__init__()` в
`tests/unit/test_analysis_*` плюс `test_consilium_live_stream_integration.py`),
ни одного нового. `tests/unit/test_qwen_client.py` по-прежнему не собирается и
исключался из прогонов.

## 2026-08-31 — selfreview-03

Четыре новые группы метрик в том же `reports/metrics.py`: расхождение стадий
анализа, дубли сюжетов, деньги и скорость. Схема и API не тронуты — группы
приезжают ключами в существующем `system_reports.metrics` (JSONB).

Тронуто файлов: 8 (5 new, 3 mod).

| Файл | | Что |
|---|---|---|
| `src/reports/metrics.py` | mod | четыре группы: `Divergence`, `Duplicates`, `Cost`, `Speed` — дата-классы, константы и по одному коллектору на группу |
| `tests/integration/test_reports_metrics_divergence.py` | new | 11 тестов: три вида расхождения, согласие, случай с активом/прогоном/обеими сторонами, чужой прогон, потолок списка |
| `tests/integration/test_reports_metrics_duplicates.py` | new | 10 тестов: восемь пересказов внутри минуты — один сюжет, окно как константа, другой источник/актив/зазор, статья без актива |
| `tests/integration/test_reports_metrics_cost.py` | new | 9 тестов: разбивка по стадии, модели и прогону, цена сигнала и сделки, нераспознанный тег, деньги строкой в JSON |
| `tests/integration/test_reports_metrics_speed.py` | new | 8 тестов: длительность прогона, незавершённый прогон, латентность стадий, самые долгие вызовы и их потолок |
| `tests/integration/_reports_seed.py` | mod | `insert_llm_call`; у `insert_run` появилось `finished_at`, у новости — `source`/`published_at`, у классификации — `direction`/`latency_ms` |
| `frontend/src/api/reports.ts` | mod | типы четырёх групп; поля объявлены необязательными — старые отчёты их не несут |
| `frontend/src/pages/ReportsPage.tsx` | mod | четыре новых блока таблиц в детали отчёта плюс форматирование денег и длительностей |
| `docs/adr/0027-divergence-duplicates-cost-and-speed-metrics.md` | new | чем считать каждую из четырёх групп, когда точной опоры в схеме нет |

### На что смотреть ревьюеру

Связь стадий держится на `llm_calls.run_id`. Колонки «прогон» у
`news_classifications` нет, и единственная запись о том, какой тик видел какую
новость, — строка в `llm_calls`. Тот же join уже применяет
`analysis.repo.list_classifications_for_run_and_asset`. Цена решения: если
стадия 1 перестанет писать строку `llm_calls`, расхождение молча обнулится —
ломаться будет нечему.

Правило дублей — эвристика, и число читается как нижняя оценка. Один источник,
один актив, окно `DUPLICATE_WINDOW = 30 минут`; статья без назначенного актива
всегда сама себе сюжет. Схлопывание считается в Python именно затем, чтобы
порог был константой модуля, а не числом внутри запроса.

Деньги берутся только из `llm_calls`. Ход консилиума лежит и в
`asset_synthesis.cost_usd`, классификация — и в `news_classifications.cost_usd`;
сложение двух источников биллит прогон дважды, на эти грабли уже наступал
`analysis_stats_for_run`. Стадия определяется по `llm_calls.decision`,
незнакомый тег идёт в корзину `other` — переименование тега в `analysis` видно
в отчёте, а не теряется.

У `llm_calls` нет колонки длительности, поэтому «самые долгие вызовы» читаются
из `news_classifications.latency_ms` и `asset_synthesis.latency_ms` — двух
таблиц, где часы вообще есть. Стадия консилиума в разбивку по длительностям не
попадает: у `consilium_turns` латентности нет.

Каждый список (случаи расхождения, кластеры дублей, модели, прогоны, долгие
вызовы) ограничен именованной константой и несёт флаг `truncated`. Деньги едут
в JSONB строкой фиксированного масштаба — типа Decimal в JSON нет.

Четыре новых поля во фронтовом `ReportMetrics` объявлены необязательными
намеренно: отчёты слайса 02 уже лежат в таблице и этих групп не содержат. UI
показывает по ним «собран раньше, чем появилась группа».

`ruff check src tests` и `mypy --strict src` чисты, фронт — `tsc --noEmit` и
`oxlint` чисты. Новых тестов 38, все зелёные. Вся сюита: 473 passed, 48 failed —
те же самые 48, что падают на входе в задачу (`AnalysisServiceImpl.__init__()`
в `tests/unit/test_analysis_*.py` и `test_consilium_live_stream_integration.py`).
`tests/unit/test_qwen_client.py` по-прежнему не собирается; прогоны делались с
`--ignore` на него.

## 2026-08-31 — selfreview-02

Скелет отчётов: таблица `system_reports`, две первые группы метрик, вкладка
Reports и ручная сборка за произвольное окно. Задача `daily_report` из слайса 01
включена и получила обработчик.

Тронуто файлов: 16 (12 new, 4 mod).

| Файл | | Что |
|---|---|---|
| `src/reports/metrics.py` | new | воронка потерь по шести таблицам и счётчики тегов агрегатора; только `SELECT`, часов внутри нет |
| `src/reports/models.py` | new | `SystemReport` — период, тип, `metrics` JSONB, `narrative` (пока NULL), `cost_usd` |
| `src/reports/repo.py` | new | вставка, список «новые сверху», выборка по id; ORM-строка наружу не выходит |
| `src/reports/services.py` | new | период → метрики → строка; окно дневного прогона и обработчик `daily_report` |
| `src/reports/api.py` | new | `GET /api/reports`, `GET /api/reports/{id}`, `POST /api/reports/collect` |
| `alembic/versions/a1c2d3e4f5a6_system_reports.py` | new | создаёт таблицу и включает `daily_report`; `downgrade` отменяет оба действия |
| `tests/integration/test_reports_metrics_funnel.py` | new | 7 тестов: каждый этап, сужение, полуоткрытый период, пустое окно, доли, детерминированность |
| `tests/integration/test_reports_metrics_refusals.py` | new | 6 тестов: все теги, фиксированная форма, `unrecorded`, вето по `consilium_verdicts` |
| `tests/integration/test_reports_services.py` | new | 5 тестов: одна строка на период, JSONB туда-обратно, пустой период, порядок списка, обратный период |
| `tests/integration/test_reports_api.py` | new | 7 тестов: список, ручная сборка, деталь, 404, 422 на обратный период и чужой тип |
| `tests/integration/test_system_reports_migration.py` | new | обратимость: down дропает таблицу и гасит задачу, up возвращает оба |
| `tests/unit/test_reports_daily_job.py` | new | окно дневного прогона, стык соседних окон, диспетчеризация `daily_report` |
| `tests/integration/conftest.py` | new | движок на тестовой БД и **не**-autouse очистка таблиц конвейера |
| `tests/integration/_reports_seed.py` | new | засев строк сырым SQL — предмет проверки это SQL, через ту же ORM его мерить нельзя |
| `src/scheduler/main.py` | mod | `daily_report` в `JOB_HANDLERS`; `weekly_report` по-прежнему инертен |
| `src/web/main.py` | mod | регистрация роутера отчётов |
| `frontend/src/api/reports.ts`, `frontend/src/pages/ReportsPage.tsx`, `frontend/src/App.tsx` | new / new / mod | вкладка Reports: список, полный отчёт с двумя таблицами, три окна ручной сборки |
| `tests/unit/test_scheduler.py`, `tests/integration/test_settings_schedules.py` | mod | два утверждения слайса 01 устарели: обработчиков теперь два, `daily_report` включён |

### На что смотреть ревьюеру

Тег причины отказа **персистится**, но не колонкой: модератор кладёт его в
`asset_synthesis.raw_response` под ключом `decision`. Метрики читают оттуда —
это контракт между `analysis` и `reports`, зафиксированный в ADR-0026.
Переименование ключа ломает отчёты, и об этом скажет только тест.

Синтез без ключа `decision` (одноагентный синтезатор, доконсилиумные строки)
идёт в корзину `unrecorded`, а не пропадает: сумма счётчиков равна числу
синтезов за период.

Исполнением считается только `status = 'CONFIRMED'`. Сделка, застрявшая в
`PENDING` на момент сборки, попадёт в отчёт как потеря и задним числом не
досчитается — период режется по `created_at`.

Дневной прогон покрывает 24 часа назад от момента запуска, а не календарные
сутки: задача стоит на 20:00, и календарный день оставил бы вечер вне отчётов.

`tests/integration/conftest.py` заведён впервые. Фикстура очистки **не**
autouse намеренно — остальная интеграционная сюита засевает те же таблицы.

`ruff check src tests` и `mypy --strict src` чисты; `tsc --noEmit` и `oxlint`
чисты. Новых тестов 30, все зелёные. Вся сюита: 48 падений — те же самые 48,
унаследованные от main (`AnalysisServiceImpl.__init__()`), число не выросло.
`tests/unit/test_qwen_client.py` по-прежнему не собирается; прогоны делались
с `--ignore` на этот файл.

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

## 2026-08-30 — run11-03-price-precision

Цены хранились как `Numeric(18,4)` по всей цепочке `prices → signals →
trade_intents → trades`. Инструмент дешевле полкопейки округлялся до нуля:
BTTUSD с котировкой 2.844E-7 лежал в базе как `0.0000`, дальше индикаторы
считали по плоскому нулевому окну и отдавали RSI 50 / SMA 0, а промпт видел
бесплатный актив. Ширина поднята до `Numeric(28,12)`, вырожденное окно
индикаторов теперь даёт `None`.

Тронуто 10 файлов.

| Файл | Статус | Что |
|---|---|---|
| `src/shared/db/numeric.py` | new | `PRICE_NUMERIC` — одна ширина на все ценовые колонки |
| `src/prices/models.py` | mod | OHLCV на `PRICE_NUMERIC` |
| `src/analysis/models.py` | mod | три ценовые колонки `signals` |
| `src/execution/models.py` | mod | ценовые колонки `trade_intents` и `trades` |
| `src/prices/indicators.py` | mod | `is_degenerate_window`, `rsi_or_none`, `sma_or_none` |
| `src/prices/api.py` | mod | реэкспорт новых функций |
| `src/orchestrator/services.py` | mod | синт зовёт `*_or_none` вместо голых формул |
| `alembic/versions/d1e2f3a4b5c6_price_precision.py` | new | 15 колонок на `Numeric(28,12)` + удаление обнулённых свечей |
| `alembic/versions/c2d3e4f5a6b7_epic_name_asset_class.py` | new | переименованная ревизия (была коллизия id) |
| `tests/unit/test_indicators.py` | mod | 11 тестов на вырожденное окно |
| `tests/integration/test_prices_backfill.py` | mod | round-trip 2.844E-7; строковые ожидания под scale 12 |

### На что смотреть ревьюеру

1. **Коллизия ревизий, исправленная попутно.** `c1d2e3f4a5b6` был занят дважды —
   `trades_active_per_asset_index` и `epic_name_asset_class` (коммит 13388ef).
   Alembic оставлял в карте первый, второй уходил в тень, а цепочка получала две
   головы: `alembic upgrade head` падал, то есть вся интеграционная сюита была
   красной и `epic_name_asset_class` нигде не применялся. Отсюда вывод, что
   переименовать его id безопасно. Если у кого-то в dev-БД он всё же отмечен —
   надо руками поправить `alembic_version`.
2. **Миграция удаляет строки `prices`**, где хоть одна цена `<= 0`. Значение там
   потеряно, а не усечено; `UNIQUE(epic, ts, resolution)` даст следующему
   `backfill-prices` их перезалить. Downgrade схему вернёт, данные — нет.
3. **Перезалив истории не выполнен** — это операция на живой БД, не код. После
   применения миграции нужен `hedge1-cli backfill-prices` по всем разрешениям.
4. `size` в `trade_intents`/`trades` остался `Numeric(18,6)`: это не цена, а
   объём, и 12 целых знаков хватает даже на миллиардные позиции в BTTUSD.

Тесты **не прогонялись**: Docker выключен, корневой `conftest.py` поднимает
Postgres в testcontainers для любого теста, включая unit. `ruff check src tests`
и `mypy --strict src` чисты, `alembic heads` даёт одну голову, все 24 теста
`tests/unit/test_indicators.py` прогнаны прямым вызовом функций без pytest.
Не проверено на живой БД: сама миграция и round-trip 2.844E-7.

## 2026-08-30 — run11-05-asset-mention-check

run11-01 назвал инструменты в промпте, но никто не проверял результат: если
классификатор всё равно выбрал эпик, которого в статье нет, это ниоткуда
не видно. Теперь после ответа классификатора сервис сверяет выбранный эпик со
словарём терминов по `title + snippet + full_text` и пишет в лог
`classification_asset_unmentioned`. Классификация при этом сохраняется как
раньше — режем только логом, потому что доля ложных срабатываний словаря
неизвестна.

Словарь строится из колонки `name` (метаданные брокера), а не из `keyword`:
`keyword` — это поисковый запрос, у строки BTTUSD там может лежать «bitcoin»,
и совпадение по нему подтвердило бы ровно ту ошибку, которую ищем.

| Файл | Статус | Что |
| --- | --- | --- |
| `src/analysis/instruments.py` | mod | `build_mention_terms`, `asset_is_mentioned`, тип `InstrumentTerms` |
| `src/analysis/services.py` | mod | параметр `instrument_terms`, метод `_check_asset_mention`, вызов в `classify_and_persist` |
| `src/analysis/api.py` | mod | `get_instrument_terms`, проброс `instrument_terms` в `analysis_service_cm` |
| `src/orchestrator/services.py` | mod | чтение словаря раз в тик рядом с метками |
| `tests/unit/test_asset_mention_check.py` | new | 11 тестов: словарь, совпадение по границе слова, лог сервиса |

### На что смотреть ревьюеру

1. **Совпадение одностороннее по замыслу.** Термины — это эпик, полное имя
   инструмента и его слова длиннее двух символов за вычетом брокерского
   мусора (`spot`, `index`, `inc`). Общее слово вроде «natural» из «Natural
   Gas» даст ложное *упоминание* — цена этого одна пропущенная строка в логе.
   Обратная ошибка стоила бы ложной тревоги, которую пришлось бы разбирать.
2. **Молчим, когда терминов нет.** Строка эпика, загруженная до появления
   колонки `name`, иначе давала бы предупреждение на каждой статье.
3. **Порог `_MIN_TERM_LEN = 3`** отсекает «US» из «US Crude Oil», но оставляет
   «oil». Если в списке появятся тикеры из двух букв, порог придётся пересмотреть.

Тесты **не прогонялись через pytest**: Docker выключен, корневой `conftest.py`
поднимает Postgres в testcontainers для любого теста, включая unit. Все
11 проверок из нового файла прогнаны прямым вызовом функций и метода сервиса
без pytest — зелёные. `ruff check src tests` и `mypy --strict src` чисты.

## 2026-08-30 — run11-06-news-dedup

Одна статья, разложенная по трём URL, занимала три слота в паке консилиума и
читалась как три независимых подтверждения. Схлопывание по нормализованному
заголовку (`_dedupe_by_title`) уже стояло в `analysis/services.py` — оно
чинит пак, но не хранилище: в таблице `news` те же три копии продолжали
лежать отдельными строками, потому что `url_hash` считался от сырого URL.

Ключ теперь считается от канонической формы URL. Отбрасывается только то, что
не может адресовать другой документ: параметры кампаний (`utm_*`, `fbclid`,
`gclid` и родня), фрагмент, порт по умолчанию, конечный слеш, регистр схемы и
хоста. Регистр пути и все прочие query-параметры сохраняются — `?id=42` это
другая статья. Порядок параметров приводится к отсортированному, чтобы ключ
не зависел от того, как ссылку собрал издатель.

Миграция `e2f3a4b5c6d7` пересчитывает `url_hash` у лежащих строк. Без неё
первый же тик считает всю базу новой: строка хранит хеш от сырого URL,
фетчер считает нормализованный, pre-query промахивается, и окно
переустанавливается и перескрейпливается заново.

| Файл | Статус | Что |
| --- | --- | --- |
| `src/news/url_key.py` | new | `normalize_url` и `hash_url` — канонический ключ статьи |
| `src/news/adapters/current_api.py` | mod | `_prepare_rows` хеширует канонический URL вместо сырого |
| `alembic/versions/e2f3a4b5c6d7_news_url_hash_normalized.py` | new | backfill `news.url_hash`, обратимая |
| `tests/unit/test_news_url_key.py` | new | 12 проверок нормализации и хеша |
| `tests/unit/test_news_ingest_dedup.py` | new | 2 проверки: варианты схлопываются, разные статьи — нет |

### На что смотреть ревьюеру

1. **Коллизии при backfill не сливаются, а обходятся.** Когда несколько
   лежащих строк дают один канонический URL, перевешивается только строка с
   наименьшим `id`, остальные остаются со старым хешем. Удалить их нельзя:
   на них ссылается `news_classifications`, и удаление либо упало бы на
   внешнем ключе, либо молча снесло историю анализа. Стоит это ничего —
   будущие фетчи всё равно попадают в перевешенную строку.
2. **Нормализация в миграции продублирована намеренно.** Миграция обязана
   воспроизводить те хеши, которые записала, даже когда `url_key.py` поменяет
   правила. Совпадение копии с оригиналом проверено прогоном обеих функций на
   одном наборе URL.
3. **`url_whitelist.url_hash` не тронут.** Эта таблица считает блокировки
   скрапера по конкретному адресу, который реально запрашивался, и общего
   ключа статьи ей не нужно.
4. **`create_uuid_for_news` тоже оставлен на сыром URL.** Второй уникальный
   ключ проверяется уже после того, как `url_hash` отсёк дубли в pre-query,
   так что расхождение недостижимо, а перенос потребовал бы второго backfill.

Тесты **не прогонялись через pytest**: Docker выключен, корневой `conftest.py`
поднимает Postgres в testcontainers для любого теста, включая unit. Все
14 проверок из двух новых файлов прогнаны прямым вызовом функций без pytest —
зелёные. Сама миграция на живой базе не выполнялась. `ruff check src tests` и
`mypy --strict src` чисты, миграция отдельно проверена `mypy --strict`.

## 2026-08-30 — run11-07-veto-calibration

Одно NONE от критика с уверенностью выше порога отменяет двух согласных
аналитиков. Сколько сигналов это стоило — никто не считал, поэтому
`CONSILIUM_VETO_THRESHOLD` был поставлен наугад. Сессия закрывает три вещи:
инструмент замера, объяснение модели, что значит confidence при NONE, и подъём
порога 0.8 → 0.9.

Замер устроен так, что одна выгрузка отвечает на вопрос при любом пороге.
`summarize_veto` прогоняет каждый синтез через `aggregate()` с заведомо
недостижимым порогом (2.0), получает большинство, которое стояло бы без вето,
и складывает сырые confidence всех NONE критика против таких большинств.
Дальше `overrides_at(t)` считает по этому же массиву, сколько сигналов
погибло бы при 0.80/0.85/0.90/0.95.

| Файл | Статус | Что |
| --- | --- | --- |
| `src/analysis/consilium/veto_stats.py` | new | `VetoStats`, `summarize_veto`, `format_report` |
| `src/cli/commands/veto_stats.py` | new | команда `hedge1-cli veto-stats [--runs N]` |
| `src/cli/main.py` | mod | регистрация команды |
| `src/analysis/repo.py` | mod | `fetch_verdicts_for_recent_runs` — вердикты последних N тиков |
| `src/analysis/adapters/openai.py` | mod | `description` у `direction` и `confidence` в обеих схемах голоса |
| `src/analysis/consilium/moderator.py` | mod | фраза про NONE-confidence в `_vote_messages` |
| `src/shared/config.py` | mod | дефолт порога 0.9 + описание семантики |
| `docker-compose.yml` | mod | `CONSILIUM_VETO_THRESHOLD` 0.8 → 0.9 в трёх сервисах |
| `tests/unit/test_consilium_veto_stats.py` | new | 7 тестов правила подсчёта и отчёта |
| `tests/unit/test_vote_none_confidence_semantics.py` | new | 3 теста: описания в схемах и фраза в промпте |

### На что смотреть ревьюеру

1. **Порог 0.9 не выведен из данных.** Это нижняя граница из тикета, парная
   к новой формулировке промпта: «0.9+ только за конкретный дисквалифицирующий
   факт». Направление правки безопасно — вето становится реже, а аудит прогона
   ругался ровно на его абсолютность. Настоящее число даст `veto-stats`.
2. **Замер не снят.** Рабочая БД живёт в Docker, демон в ночном прогоне
   недоступен, а `localhost:5432` — чужой инстанс без роли `hedge1`. Критерий
   готовности тикета («известно, сколько сигналов режет вето») пока не выполнен,
   тикет оставлен в `in-work` с описанием оставшегося шага.
3. **Описания полей — единственная точка на все три адаптера.** OpenRouter
   и Claude CLI переиспользуют `_VOTE_JSON_SCHEMA` из `adapters/openai.py`,
   так что правка одного файла закрывает все места.
4. **`_VETO_DISABLED = 2.0`** опирается на то, что confidence нормализуется
   в [0, 1] (`_normalize_confidence`). Если нормализация исчезнет, отключение
   вето перестанет быть надёжным.

Тесты **не прогонялись через pytest**: Docker выключен, корневой `conftest.py`
поднимает Postgres в testcontainers для любого теста, включая unit. Все
10 проверок из двух новых файлов прогнаны прямым вызовом функций без pytest —
зелёные; вся сюита (380 тестов) собирается без ошибок импорта, кроме
доставшегося от прошлых коммитов `tests/unit/test_qwen_client.py`, который
импортирует удалённый модуль `src.analysis.adapters.qwen`. SQL нового запроса
скомпилирован без базы. `ruff check src tests` и `mypy --strict src` чисты.

---

## 2026-08-30 — run11-09-filter-impact-score

Фильтр релевантности пропускал новость, когда `confidence >= threshold`. Но
confidence отвечает на вопрос «насколько модель уверена в собственном вердикте»,
а не «насколько новость может подвинуть цену». В прогоне #11 кликбейт с
упоминанием Tesla прошёл с confidence 0.85. Сессия разводит эти два числа:
модель возвращает отдельный `impact` по заякоренной шкале, гейт сравнивает
именно его, confidence остаётся телеметрией.

Шкала задана в промпте якорями с примерами (0.0 — кликбейт и пересказ старой
новости, 0.3 — фон, 0.5 — умеренный драйвер одного инструмента, 0.8 — прямой
датированный драйвер, 1.0 — рыночный шок) и явной оговоркой: уверенный вердикт
о новости, которая ничего не двигает, — это impact 0.0, а не 0.85.

Порог перекалиброван 0.6 → 0.4. Старое число читало другую шкалу и переносить
его буквально нельзя. 0.4 стоит между «фон» (0.3) и «умеренный драйвер» (0.5):
фильтр — грубый предварительный отсев перед классификатором, поэтому пограничная
отраслевая новость проходит, а нулевой по влиянию кликбейт — нет.

| Файл | Статус | Что |
| --- | --- | --- |
| `src/analysis/adapters/openai.py` | mod | `impact` в `_FILTER_JSON_SCHEMA`, якоря шкалы `_IMPACT_SCALE`, `_opt_float`, разбор через `.get()` |
| `src/analysis/services.py` | mod | гейт по `impact`, запись обоих чисел, `_opt_decimal` |
| `src/analysis/schemas.py` | mod | `FilterOutcome.impact` |
| `src/analysis/models.py` | mod | колонка `llm_calls.impact` |
| `src/analysis/repo.py` | mod | `record_llm_call(impact=...)`, borderline считается по `impact` |
| `src/shared/config.py` | mod | `filter_relevance_threshold` 0.6 → 0.4 + описание шкалы |
| `alembic/versions/a4b5c6d7e8f9_llm_calls_impact.py` | new | nullable-колонка `impact`, обратимая |
| `docker-compose.yml` | mod | `FILTER_RELEVANCE_THRESHOLD` 0.6 → 0.4 в трёх сервисах |
| `frontend/src/pages/AiPage.tsx` | mod | подпись borderline называет impact |
| `tests/unit/test_analysis_filter_impact_gate.py` | new | 7 тестов: гейт, деградация без поля, схема, якоря промпта |
| `tests/unit/test_analysis_filter_run_id.py` | mod | конструктор сервиса приведён к текущей сигнатуре |
| `tests/integration/test_llm_period_repo.py` | mod | borderline проверяется по `impact` |
| `tests/integration/test_llm_endpoints.py` | mod | сид несёт `impact`, ожидание borderline пересчитано |

### На что смотреть ревьюеру

1. **Порог 0.4 выведен из якорей промпта, а не из данных.** Никакой выборки
   размеченных новостей нет. Число можно проверить только прогоном: метрика
   borderline теперь считается по `impact` и показывает, сколько статей
   сдвинул бы шаг порога.
2. **`impact = None` не роняет статью.** Если модель ответила без поля, гейт
   деградирует до булева `relevant`, пишет warning и оставляет колонку NULL.
   Альтернатива — считать отсутствие поля нулём — тихо выкосила бы весь поток.
   Ровно по этой причине `impact` и `confidence` читаются через `.get()`:
   `KeyError` внутри fail-closed `except` превратил бы разбираемый ответ
   в потерянную статью.
3. **`confidence` стал `float | None`.** Он больше ни на что не влияет, и
   подставлять 0.0 вместо отсутствующего значения означало бы записать в
   телеметрию число, которого модель не называла.
4. **Колонка добавлена, а не переиспользована.** `qwen_confidence` остаётся
   как есть: старые строки в ней осмысленны, а смешивать в одной колонке два
   разных смысла — потерять историю.

Тесты через pytest прогнаны частично: Docker-демон недоступен, а корневой
`conftest.py` поднимает Postgres в testcontainers для любого теста, включая
unit. Юнит-тесты прогнаны с `--noconftest` — 7 новых зелёные, вся unit-сюита
219 passed. Интеграционные (`test_llm_period_repo.py`, `test_llm_endpoints.py`)
и сама миграция **не проверены**. Красное в unit-сюите досталось от прошлых
коммитов и к этой правке отношения не имеет: `test_qwen_client.py` импортирует
удалённый `src.analysis.adapters.qwen`, а `test_analysis_wave1_concurrency.py`
и `test_analysis_wave2_synth.py` передают в конструктор снятый параметр
`ollama_url`. `ruff check src tests` и `mypy --strict src` чисты.

---

## 2026-08-30 — run11-11-source-and-date-in-pack

Пак, который видят места консилиума и одношаговый синтезатор, состоял из
заголовка, тела и вердикта классификатора. Ни издателя, ни даты публикации в
нём не было: репост в блоге и сообщение ленты Reuters читались одинаково, а
единственной временной метки в промпте не было вовсе — трёхдневная новость
весила столько же, сколько поданная десять минут назад.

Источник берётся из хоста URL, а не из `News.source`: Currents кладёт в это
поле автора («Kyle Torpey»), и печать его как источника — ровно то, что не
давало отличить агентство от блога. Разобрать URL не удалось — печатается
`(unknown source)`, потому что пустое поле место прочтёт как вымаранный
источник.

Кортеж `(title, body, direction, confidence)` заменён на `PackItem`. Кортеж был
зашит позиционно в модератор, два адаптера и шесть тестовых модулей, так что
любое новое поле пака означало правку во всех точках сразу. `PackItem.body`
приходит уже разрешённым и обрезанным из `analysis.services` — рендереры не
трогают `full_text`/`snippet` сами.

В контекст мест добавлен `fetched_at` котировки: без него места не могли
сопоставить возраст котировки с возрастом новости. Одношаговый промпт
адаптеров эту метку печатал и раньше.

| Файл | Статус | Что |
| --- | --- | --- |
| `src/analysis/schemas.py` | mod | `PackItem` + `published_label()`, поля `url`/`source` в `ClassifiedNewsItem` |
| `src/analysis/services.py` | mod | `_source_domain`, `_pack_items`, заполнение `url`/`source` в волне 1 |
| `src/analysis/consilium/moderator.py` | mod | строка провенанса в паке, `fetched_at` в блоке котировки, тип `list[PackItem]` |
| `src/analysis/adapters/openai.py` | mod | `_format_news_pack`/`_format_weighted_vote` по `PackItem`, источник и дата в блоке |
| `src/analysis/adapters/openrouter.py` | mod | сигнатура `synthesize` по `PackItem` |
| `tests/unit/test_pack_provenance.py` | new | домен вместо автора, провенанс в обоих рендерерах, метка котировки |
| `tests/unit/test_consilium_fulltext_pack.py` | mod | `_render_context` вызывается с `PackItem` |
| `tests/unit/test_analysis_consilium_moderator.py` | mod | то же для `Moderator.run` |
| `tests/unit/test_analysis_openrouter_client.py` | mod | пак в `synthesize` |
| `tests/unit/test_analysis_prompt_text_capture.py` | mod | пак в `synthesize` |
| `tests/unit/test_analysis_wave2_synth.py` | mod | тип захваченного пака |

Docker-демон недоступен, поэтому корневой `conftest.py` (testcontainers
Postgres, autouse на сессию) роняет любой прогон. Юнит-тесты прогнаны с
`--noconftest`: 36 зелёных по затронутым файлам, вся unit-сюита 226 passed.
Интеграционные тесты **не проверены**. Красное досталось от прошлых коммитов и
воспроизводится на чистом HEAD: `test_qwen_client.py` импортирует удалённый
`src.analysis.adapters.qwen`; `test_analysis_wave1_concurrency.py` и
`test_analysis_wave2_synth.py` передают снятый параметр `ollama_url`;
`test_analysis_claude_cli_client.py::test_unrelated_prompt_falls_back_to_the_full_message`
и `test_consilium_live_stream_integration.py::test_run_synth_wave_streams_turns_into_progress`
падали до правки — проверено прогоном на `git stash`. `ruff check src tests` и
`mypy --strict src` чисты.

## 2026-08-31 — selfreview-01

Расписание переехало из константы `CRON_EXPR` в таблицу `job_schedules`.
Планировщик перечитывает её каждую итерацию и спит не дольше 30 секунд,
поэтому правка во вкладке Settings подхватывается без рестарта контейнера.

Три вещи, которые стоит проверить внимательно.

Смысл `last_run_at` — это слот cron, для которого задача запустилась, а не
момент окончания прогона. Отметка ставится **до** вызова обработчика: иначе
часовой прогон успел бы стартовать второй раз на следующем опросе.

Политика пропущенного тика из ADR-0021 держится на окне
`MISSED_TICK_GRACE_SECONDS = 90` в `scheduler/schedules.py`. Окно обязано быть
шире интервала опроса (30 с), иначе слот, попавший между двумя опросами,
потерялся бы; и заметно уже самой частой каденции, иначе тик, пропущенный за
время простоя, воскрес бы часом позже. Пара констант связана — правка одной без
другой ломает инвариант, и на это есть тест.

Планировщик получил зависимость от БД на пути таймингов. Сбой чтения
логируется и цикл продолжает работу; нечитаемая строка (cron или зона, правленые
прямо в SQL) пропускается, остальные задачи идут дальше.

Тронуто файлов: 13 (7 new, 6 mod).

| Файл | | Что |
|---|---|---|
| `src/scheduler/schedules.py` | new | расписание как доменное понятие: валидация cron и зоны, следующий запуск по местным часам, окно пропущенного тика |
| `alembic/versions/d8e9f0a1b2c3_job_schedules.py` | new | таблица `job_schedules` + засев трёх строк; `downgrade` дропает таблицу |
| `tests/unit/test_scheduler_schedules.py` | new | 20 тестов: обе стороны перехода на летнее время, невалидный cron, незнакомая зона, `enabled: false`, отказ догонять |
| `tests/unit/test_scheduler.py` | mod | переписан под цикл, читающий БД: диспетчеризация по `job_name`, потолок сна, живучесть при мёртвой БД |
| `tests/integration/test_scheduler_reads_db.py` | new | планировщик на настоящей таблице: запуск по строке, правка без рестарта, 20:00 по Берлину летом и зимой |
| `tests/integration/test_settings_schedules.py` | new | засев миграции, валидация на записи, `record_run`, эндпоинты списка и обновления |
| `tests/integration/test_job_schedules_migration.py` | new | обратимость: down на одну ревизию, таблицы нет, up — три строки на месте |
| `src/scheduler/main.py` | mod | `CRON_EXPR` удалена; цикл читает `job_schedules`, диспетчеризует через `JOB_HANDLERS`, спит не дольше `POLL_INTERVAL_SECONDS` |
| `src/settings/models.py` | mod | ORM-модель `JobScheduleRow` рядом с `ConsiliumSettings` |
| `src/settings/repo.py` | mod | `list_schedules` / `update_schedule` / `record_run` по образцу консилиума |
| `src/settings/api.py` | mod | `GET /api/settings/schedules`, `PUT /api/settings/schedules/{job_name}`; невалидный cron и зона → 422, неизвестная задача → 404 |
| `src/dashboard/router.py` | mod | `/orchestrator/schedule` берёт строку из БД вместо удалённой константы; `next_run` стал nullable |
| `frontend/src/api/schedules.ts`, `frontend/src/pages/SettingsPage.tsx` | new / mod | редактор трёх расписаний во вкладке Settings с вычисленным временем следующего запуска |

`ruff check src tests` и `mypy --strict src` чисты. Новых тестов 60, все зелёные.
Вся сюита: 48 падений — те же самые 48, что падают на чистом HEAD (сверено
прогоном в отдельном worktree, множества имён совпадают побайтно). Плюс
`tests/unit/test_qwen_client.py` не собирается — импортирует удалённый
`src.analysis.adapters.qwen`, поломка досталась от прошлых коммитов и роняет
сбор всей сюиты; прогоны делались с `--ignore` на этот файл.

---

## 2026-08-31 — selfreview-05

Отчёт научился говорить словами: после метрик его читает модель и пишет разбор
в `system_reports.narrative`, цена вызова идёт в `cost_usd`.

Главное ограничение слайса — объём промпта. За сутки конвейер оставляет ~1200
строк в `llm_calls` с полными `prompt_text`, ~300 реплик консилиума и ~800
новостей с телами. Ничего из этого в промпт не идёт: `narrate` принимает
`Mapping` с метриками и больше ничего, границу держит сигнатура. Внутри
`narrator.py` режет по собственным константам — `MAX_TABLE_ROWS = 20`,
`MAX_TEXT_CHARS = 200`, `MAX_PROMPT_CHARS = 20000`. Константы свои, а не
заимствованные у групп метрик: группа, которая завтра отрастит длинный список,
не должна уметь раздуть промпт. На это есть тест: стократный период даёт промпт
не длиннее чем в полтора раза, тогда как сам блок метрик растёт больше чем в
пятьдесят.

Рендерер идёт по структуре, а не по именам групп — скаляры в строки
`ключ: значение`, списки записей в таблицы, вложенные словари в подразделы.
Десятая группа метрик отрисуется без правки нарратора.

Отказ провайдера не стоит отчёта. Метрики коммитятся до вызова, текст
дописывается вторым UPDATE. Отказ, таймаут, ненастроенный ключ, нарушение
контракта исключением — всё оставляет строку с числами и `narrative IS NULL`,
что в списке читается как `has_narrative: false`, а в карточке — явной строкой
«разбор не собран», а не спрятанным разделом.

Вызов идёт через новый `analysis.api.complete_text` — ADR-0013 держит клиентов
провайдеров внутри `analysis/`, и `reports` не заводит своего HTTP-клиента.
`OpenAIClient.chat` теперь делегирует туда же, а тариф считается по таблице
`_TARIFFS` вместо одной зашитой ставки gpt-5.5: модель разбора настраиваемая, и
цена должна следовать за ней. Неизвестная модель тарифицируется по самой дорогой
известной ставке — занизить цену значит незаметно пройти мимо потолка ADR-0015.
В `llm_calls` вызов не пишется: это леджер конвейера, и расход отчёта стал бы
расходом конвейера в метриках следующего отчёта.

Тронуто файлов: 24 (6 new, 18 mod).

| Файл | | Что |
|---|---|---|
| `src/reports/narrator.py` | new | промпт из метрик, ограничения объёма, `LLMNarrator` — fail-closed по контракту |
| `alembic/versions/b2c3d4e5f6a8_report_settings.py` | new | однострочная таблица `report_settings`; `downgrade` дропает её |
| `tests/unit/test_reports_narrator.py` | new | 11 тестов: числа в промпте, запрет выдуманной статистики, обрезка текста и таблиц, рост промпта, отказ и пустой ответ |
| `tests/integration/test_reports_narrative.py` | new | текст и цена в строке; отказ и исключение оставляют метрики и отчёт в списке; нарратору показаны только метрики |
| `tests/integration/test_settings_reports.py` | new | засев из env, сохранение поверх, пустое имя модели отклонено |
| `frontend/src/components/reports/NarrativeBlock.tsx` | new | разбор над таблицами; несобранный текст назван, а не спрятан |
| `src/reports/services.py` | mod | шаг разбора после метрик, `configured_narrator` из строки настроек, широкий catch с логом |
| `src/reports/repo.py` | mod | `attach_narrative` — вторая запись, поверх уже сохранённых метрик |
| `src/reports/models.py`, `src/reports/__init__.py` | mod | комментарии про «позднейший слайс» заменены на то, что есть |
| `src/settings/models.py` | mod | `ReportSettings` рядом с `ConsiliumSettings`; ширина имени модели вынесена в `MODEL_NAME_MAX_LENGTH` |
| `src/settings/repo.py`, `defaults.py`, `api.py` | mod | `ReportConfig`, `load_report` / `save_report`, `GET`/`PUT /api/settings/reports` |
| `src/analysis/api.py` | mod | `complete_text` — единственная дверь к LLM для не-торговых вызовов |
| `src/analysis/adapters/openai.py` | mod | `complete_text` с моделью аргументом, `chat` делегирует, тариф по таблице |
| `src/shared/config.py`, `docker-compose.yml` | mod | `REPORT_NARRATOR_MODEL` со значением по умолчанию `gpt-5.5` |
| `frontend/src/api/settings.ts`, `pages/SettingsPage.tsx` | mod | карточка «Report narrative» с полем модели |
| `frontend/src/components/reports/ReportDetail.tsx` | mod | разбор поднят над таблицами метрик, рендерится Markdown |
| `tests/integration/test_reports_api.py`, `test_reports_services.py` | mod | нарратор заглушён на шве: ни один тест эндпоинтов не ходит к провайдеру |
| `tests/integration/test_system_reports_migration.py` | mod | тот же обход вниз-вверх теперь проверяет и `report_settings` |

`ruff check src tests`, `mypy --strict src`, `tsc --noEmit` и `oxlint` чисты.
Новых тестов 20, все зелёные. Вся сюита: 520 passed, 48 failed — те же самые 48,
что достались от `main` (`AnalysisServiceImpl.__init__()` с неизвестным
аргументом плюс `test_consilium_live_stream_integration.py`). Прогон с
`--ignore=tests/unit/test_qwen_client.py`, как и в прошлых слайсах.

## 2026-08-31 — auth-01

У бэкенда появилась аутентификация: HTTP Basic одной зависимостью на всём
приложении (`FastAPI(dependencies=[Depends(verify_basic_auth)])`). До этого
доступ держал не код, а сеть — только tailnet видел адрес. Слайс выполняет
`issues/PRD-public-domain-auth.md` и разобран в ADR-0030.

Зависимость висит на приложении, а не на роутерах: маршрут, добавленный
завтра, защищён тем, что его подключили, а не тем, что автор вспомнил про
`Depends`. Пустая пара `BASIC_AUTH_USER` / `BASIC_AUTH_PASSWORD` выключает
гейт — иначе ломаются `make dev` и текущий tailnet-режим. Пустой считается и
половина пары: пользователь без пароля — опечатка в конфигурации, и читать её
как «пароль нулевой длины» опаснее, чем как «выключено».

Отступление от PRD, ради которого тикет вообще сейчас: `require_auth_enabled`.
Отключаемый гейт и форма кредов брокера несовместимы — маршрут не может
полагаться на защиту, которой в развёртывании нет. Эта зависимость отвечает
`403` при выключенном гейте и добавляется к нему, а не заменяет: при включённом
гейте запрос всё равно обязан принести креды. На неё обопрётся форма ключей API
из следующего тикета; тест на неё написан до самого маршрута.

Безопасность: обе половины сравниваются через `secrets.compare_digest`, и обе
всегда — ранний выход на неверном имени выдал бы временем ответа, что не так
именно имя. Оператора `==` на секретах нет; тест ловит подмену, считая вызовы
`compare_digest`. Все четыре исхода отказа (нет заголовка, чужое имя, чужой
пароль, мусор в base64) дают один `401` с `WWW-Authenticate: Basic`. Пароль
объявлен `SecretStr` и не логируется ни при каком исходе — тест пишет весь
корневой логгер на DEBUG и требует, чтобы пароля не было ни в одной строке и в
теле ответа. Белый список — константа `PUBLIC_PATHS`, сравнение по полному
пути: `/api/health` открыт для healthcheck compose, `/api/health/llm` за гейтом,
потому что рассказывает, какие ключи настроены.

Известное ограничение, записанное в ADR: `app.mount("/")` зависимостями не
покрывается, статика фронтенда отдаётся без кредов. Гейт держит `/api/*`.

Тронуто файлов: 7 (3 new, 4 mod).

| Файл | | Что |
|---|---|---|
| `src/shared/auth.py` | new | `verify_basic_auth`, `require_auth_enabled`, `PUBLIC_PATHS`, разбор заголовка и сравнение в постоянное время |
| `tests/unit/test_auth.py` | new | 18 тестов: гейт выключен/включён, половина пары, мусор в заголовке, whitelist, `require_auth_enabled`, пароль вне логов |
| `tests/integration/test_auth_gate.py` | new | 6 тестов на настоящем `create_app()`: прозрачность при пустых кредах, `401` с challenge, `/api/health` открыт всегда, тело ответа совпадает с открытым развёртыванием |
| `src/shared/config.py` | mod | `basic_auth_user: str \| None`, `basic_auth_password: SecretStr \| None`, обе по умолчанию пустые |
| `src/web/main.py` | mod | гейт в `create_app()`, в докстринге записано, что mount статики он не покрывает |
| `docker-compose.yml` | mod | обе переменные передаются в `hedge1-web`, по умолчанию пустые |
| `ops/.env.example` | mod | закомментированные `BASIC_AUTH_USER=` / `BASIC_AUTH_PASSWORD=` и предупреждение про TLS |

Сам `.env` не тронут — правило 6 CLAUDE.md.

`ruff check src tests` и `mypy --strict src` чисты. Новых тестов 24, все
зелёные. Вся сюита: 544 passed, 48 failed — те же самые 48, что достались от
`main`. Прогон с `--ignore=tests/unit/test_qwen_client.py`.

## 2026-08-31 — apikeys-01: ключи в UI, шифрование в БД, маска на чтение

Пять провайдерских ключей вводятся на странице Settings, шифруются мастер-ключом
и наружу отдаются только хвостом. Значение из БД перебивает `.env`, пустое —
проваливается на `.env`, поэтому существующее развёртывание не ломается.

Начал работу сабагент, добил я после того, как на машине кончился диск и завис
демон Docker. Обе поломки к коду отношения не имеют.

**Три вещи, на которые стоит посмотреть в первую очередь.**

`.gitignore` строкой `credentials.*` молча проглатывал `src/settings/credentials.py`
— модуль, через который весь код получает ключи. Файл существовал на диске,
но в репозиторий не попадал: ветка собралась бы только на этой машине, а деплой
на сервер упал бы на импорте. Добавлено узкое исключение
`!backend/src/settings/credentials.py`; шаблон для настоящих файлов с секретами
оставлен как был. Переименование модуля отвергнуто — это правки импортов в
полутора десятках файлов ради обхода одной строки.

`CREDENTIALS_MASTER_KEY` не пробрасывался ни в один сервис compose. Без него
контейнер не может ни зашифровать новый ключ, ни прочитать старый. Добавлен во
все четыре сервиса, читающих креды: web, cli, scheduler, reconciler.

Разрешение имени живёт в одном месте — `credentials.merge` — и возвращает
`Settings`, а не мешок строк. Поэтому `CapitalClient`, новостной клиент и
сервис анализа не заметили подмены: они как принимали `Settings`, так и
принимают.

**Починены два теста, сломанные не по делу.**

`test_credentials_masking` зависел от живого `.env`: хелпер задавал только
переданные креды, остальные подтягивались из файла на машине, и «не задано
нигде» превращалось в «лежит в `.env`». В чистом CI тест проходил, на машине
разработчика падал. Теперь хелпер гасит все пять имён явно.

`test_news_fetch_endpoint` — настоящая регрессия от этого тикета. Тест глушил
`get_settings` внутри адаптера, а эндпоинт стал брать ключ через
`resolved_settings(session)`. Подмена оказалась мимо пути, отсутствие ключа
перестало давать 503. Шов перенесён туда, где ключ разрешается на самом деле.

Тронуто файлов: 31 (10 new, 21 mod).

| Файл | | Что |
|---|---|---|
| `src/shared/crypto.py` | new | Fernet поверх `CREDENTIALS_MASTER_KEY`; отсутствие ключа и чужой ключ дают разные внятные ошибки, не молчаливый мусор |
| `src/settings/credentials.py` | new | `mask`, `merge`, `apply`, `store`, `statuses`; единственное место, где решается «БД иначе env» |
| `src/settings/verification.py` | new | проверка ключа у провайдера: вердикт из фиксированного словаря, без значения и без тела чужой ошибки |
| `src/analysis/adapters/verification.py` | new | то же для OpenAI и OpenRouter |
| `alembic/versions/c3d4e5f6a7ba_api_credentials.py` | new | однострочная таблица, по колонке на секрет, обратима |
| `tests/unit/test_crypto.py` | new | круг «зашифровал → расшифровал», чужой мастер-ключ, отсутствие ключа |
| `tests/unit/test_credentials_masking.py` | new | маска не длиннее хвоста, короткое значение не показывается, разрешение имени во всех ветках |
| `tests/integration/test_credentials_api.py` | new | 9 тестов: 403 при выключенном Basic Auth на чтение, запись и проверку; пустое поле не стирает; стирание отдельным полем; значение не течёт ни в ответ, ни в лог при записи и при проверке |
| `frontend/src/components/settings/CredentialsBlock.tsx` | new | поля `type=password` поверх маски, проверка и стирание у каждого ключа, предупреждение над парой брокера, отдельный текст при выключенном гейте |
| `src/settings/api.py` | mod | `GET`/`PUT /credentials` и `POST /credentials/{name}/verify`, все три под `require_auth_enabled` |
| `src/settings/models.py` | mod | модель `ApiCredentials`, одна строка с проверкой на синглтон |
| `src/shared/config.py` | mod | `credentials_master_key: SecretStr \| None` |
| `src/news/api.py`, `src/news/adapters/current_api.py` | mod | ключ Currents приходит разрешёнными `Settings`; добавлена дешёвая проверка ключа |
| `src/shared/clients/capital_com/client.py`, `epics.py` | mod | брокерская пара берётся через разрешение |
| `src/analysis/api.py`, `src/orchestrator/services.py` | mod | то же для ключей LLM |
| `src/cli/commands/*.py` (3) | mod | CLI-команды получают разрешённые `Settings` |
| `src/dashboard/router.py`, `src/health/router.py`, `src/prices/api.py` | mod | те же потребители |
| `src/web/main.py` | mod | `check_readable` на старте: непустая таблица без мастер-ключа роняет приложение внятно |
| `tests/integration/test_news_fetch_endpoint.py` | mod | шов перенесён на `resolved_settings` |
| `docker-compose.yml` | mod | `CREDENTIALS_MASTER_KEY` во все четыре сервиса |
| `ops/.env.example` | mod | закомментированный `CREDENTIALS_MASTER_KEY=` с командой генерации и предупреждением про потерю |
| `.gitignore` | mod | исключение для модуля `credentials.py` |
| `pyproject.toml`, `uv.lock` | mod | зависимость `cryptography` |

Сам `.env` не тронут — правило 6 CLAUDE.md.

`ruff check src tests` и `mypy --strict` чисты; на фронте `tsc --noEmit` и
oxlint чисты. Новых тестов 38, все зелёные. Вся сюита: 582 passed, 48 failed —
те же 48, что достались от `main`. Прогон с `--ignore=tests/unit/test_qwen_client.py`.

**Не проверено руками.** Страница не открывалась в браузере: форма покрыта
типами и тестами API, но живого прохода «ввёл ключ — увидел маску — нажал
проверку» не было. Стоит сделать до мержа.

**Скрипт `bashs/review-status.sh` из правила 9 CLAUDE.md в репозитории
отсутствует.** Счётчик статусов ревью посчитать нечем; маркеры проставлены
вручную.

## 2026-10-04 — codex-cli-filter + risk-position-pct-ui

Files touched: 17.

- new `src/analysis/adapters/codex_cli.py`, `tests/unit/test_analysis_codex_cli_client.py`
- new `alembic/versions/5d2f8a1c9e47_risk_settings.py`, `tests/integration/test_settings_risk.py`
- new `../frontend/src/components/PositionSizeControl.tsx`
- mod `src/analysis/{api,services}.py`, `src/orchestrator/services.py`, `src/shared/config.py`
- mod `src/settings/{api,defaults,models,repo}.py`
- mod `Dockerfile`, `../docker-compose.yml`, `../.gitignore`
- mod `../frontend/src/api/settings.ts`, `../frontend/src/pages/DashboardPage.tsx`

Baseline: 48 failing tests before and after (stale `ollama_url`, advisory lock, qwen import); no new failures.

## 2026-10-09 — chat-memory

Чат оператора с памятью: один тред, ответ модели через `analysis.api.complete_text`,
модель из новой настройки `chat_model` (по умолчанию `sonnet`). В системный промпт идут
факты из `chat_memory`, последние `HISTORY_MESSAGES` сообщений и снимок системы, собранный
только через `api.py` других модулей. После ответа фоновая задача извлекает до трёх новых
фактов (JSON) и хранит их без дублей по нормализованному ключу. Модель не ответила — 503,
сообщение оператора сохранено.

Тронуто файлов: 17 (11 new, 6 mod). `src/shared/config.py` изменён одним полем без
review-маркера: файл параллельно правит другая задача, шапку не трогали намеренно.

| Файл | | Что |
|---|---|---|
| `src/chat/__init__.py` | new | пакет чата |
| `src/chat/models.py` | new | `chat_messages`, `chat_memory` (уникальный `content_key`, FK на сообщение с `SET NULL`) |
| `src/chat/repo.py` | new | запись и чтение треда, факты через `ON CONFLICT DO NOTHING`, `SqlChatStore` |
| `src/chat/services.py` | new | сборка промпта, `reply`, `remember`, разбор JSON фактов, нормализация |
| `src/chat/snapshot.py` | new | снимок: счёт, сделки, последний отчёт, инструменты, сигналы, заголовки; каждая секция ограничена |
| `src/chat/schemas.py` | new | Pydantic DTO |
| `src/chat/api.py` | new | `/api/chat/messages`, `/api/chat/memory` |
| `alembic/versions/c9d0e1f2a3b5_chat_tables.py` | new | миграция, down_revision `d4e5f6a7b8cb` |
| `alembic/env.py` | mod | регистрация `src.chat.models` |
| `src/web/main.py` | mod | подключение роутера чата |
| `src/reports/api.py` | mod | `latest_report` — точка входа для других модулей |
| `src/shared/config.py` | mod | поле `chat_model` |
| `tests/unit/test_chat_services.py` | new | 18 тестов сервиса на фейковой модели |
| `tests/integration/test_chat_api.py` | new | 6 тестов эндпоинтов на Postgres |
| `frontend/src/api/chat.ts` | new | клиент и хуки react-query |
| `frontend/src/pages/ChatPage.tsx` | new | страница чата и панель памяти |
| `frontend/src/App.tsx` | mod | маршрут `chat` |

## 2026-10-09 — security-hardening

Files touched: 44.

- new `src/shared/csrf.py`, `alembic/versions/7b3e9c2d4f18_epic_leverage_check.py`, `../docker-compose.dev.yml`
- new `tests/unit/test_{csrf_guard,auth_startup_warning,settings_live_guards,epic_patch_leverage,docker_logs_unavailable,dashboard_broker_error_text,risk_live_quote_guards,news_parser_ssrf}.py`
- mod `src/shared/{auth,config,docker_logs}.py`, `src/web/main.py`, `src/dashboard/router.py`
- mod `src/shared/clients/capital_com/{api,models}.py`, `src/risk/services.py`, `src/news/parser.py`
- mod `tests/unit/test_{settings_dual_flag,compose_env_matches_settings}.py`, 15 `tests/integration/*` (CSRF header on ASGI clients)
- mod `Dockerfile`, `../docker-compose.yml`, `../Makefile`, `../deploy/bootstrap.sh`, `../.github/workflows/deploy.yml`
- mod `../frontend/src/api/client.ts`, `../frontend/src/APITester.tsx`

Baseline: 14 unit failures + qwen collection error before and after; no new failures.

## 2026-10-09 — news-themes

Темы новостей: секторный или макрошок со своими поисковыми запросами Currents и
корзиной эпиков. Тема ловит новость, где торгуемый инструмент не назван, и даёт
фильтру и классификатору корзину, урезанную до торгуемого набора. Сбор новостей
стал шире: пагинация, повтор на 429, бюджет запросов на тик, необязательные
категории v2. Лимит тика вынесен в настройку (600), расписание `hourly_chain`
по умолчанию — раз в час.

Файлов тронуто: 27.

- new `alembic/versions/e1f2a3b4c5d6_news_themes.py` (down `5d2f8a1c9e47`), `alembic/versions/f2a3b4c5d6e7_hourly_chain_every_hour.py`
- new `src/news/themes.py`, `src/analysis/themes.py`
- new `tests/unit/test_news_fetch_themes.py`, `tests/unit/test_analysis_themes.py`, `tests/unit/test_news_themes_seed.py`, `tests/integration/test_news_themes_api.py`
- new `../frontend/src/api/newsThemes.ts`, `../frontend/src/components/NewsThemesCard.tsx`
- mod `src/news/{adapters/current_api,api,models,repo}.py`, `src/web/main.py`
- mod `src/analysis/adapters/{openai,codex_cli}.py`, `src/analysis/{api,services}.py`
- mod `src/orchestrator/services.py`, `src/shared/config.py`
- mod `tests/unit/test_analysis_filter_{impact_gate,run_id}.py` (фейк принимает `themes`)
- mod `tests/integration/test_{advisory_lock,news_pipeline,scheduler_reads_db,settings_schedules}.py`
- mod `../frontend/src/pages/EpicsPage.tsx`

### На что смотреть ревьюеру

- `AnalysisServiceImpl` получает темы через `set_themes`, конструктор не тронут.
  Любой новый транспорт фильтра или классификатора обязан принять `themes=`.
- Бюджет запросов тратится раундами: сначала первая страница всех запросов,
  потом вторые. Источники идут round-robin, чтобы темы не ждали за эпиком с
  десятью ключевыми словами.
- 429, переживший повторы, закрывает бюджет до конца тика: на Free tier это
  исчерпанная дневная квота.

Базовая линия: unit — те же 14 падений, `test_qwen_client` не собирается;
integration — 29 падений против 34 на main, новых нет.

## 2026-10-09 — claude-accounts (TAL-2628)

Все LLM-вызовы переведены на Claude CLI с лестницей аккаунтов claude-1 → claude-2 → claude-3. OpenAI, OpenRouter и Codex удалены. Проверено вживую на трёх локальных аккаунтах: `claude-check` различает ok / limited / failed.

Files touched: 30.

- new `src/analysis/adapters/claude_accounts.py`, `src/analysis/adapters/claude_cli_filter.py`, `src/cli/commands/claude_check.py`
- new `alembic/versions/7a1c3e5f9b20_claude_only_llm.py`
- new `tests/unit/test_claude_accounts.py`, `tests/unit/test_claude_cli_filter.py`
- mod `src/analysis/adapters/claude_cli.py`, `src/analysis/{api,services}.py`, `src/orchestrator/services.py`, `src/health/router.py`, `src/cli/main.py`
- mod `src/settings/{credentials,verification,models}.py`, `src/shared/config.py`
- mod `../frontend/src/App.tsx`, `../frontend/src/api/{llm,settings}.ts`, `../frontend/src/components/settings/CredentialsBlock.tsx`
- mod `../Makefile` (claude-check), `../deploy/claude-cli.md`, `../docker-compose.yml` (модели по умолчанию)
- del `src/analysis/adapters/{codex_cli,openrouter,verification}.py` и их тесты, `tests/unit/test_qwen_client.py`
- mod устаревшие юнит-тесты сборки `AnalysisServiceImpl` (error_matrix, wave1, wave2, live_stream, filter_impact_gate, filter_run_id, asset_mention, themes, credentials_masking)

Слияния веток в эту: chat-memory (90d2426), security-hardening (ea0609e), news-themes (42c6aaa). Цепочка миграций выпрямлена: 5d2f8a1c9e47 → 7a1c3e5f9b20 → c9d0e1f2a3b5 → 7b3e9c2d4f18 → e1f2a3b4c5d6 → f2a3b4c5d6e7.

Baseline: юниты на main — 14 красных и ошибка сбора; после — 463 зелёных. Интеграционные чинятся отдельными коммитами.
