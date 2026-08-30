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
