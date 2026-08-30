# Консилиум на Claude CLI — включение на сервере

Три места консилиума (координатор, аналитик, критик) умеют работать через два
транспорта. По умолчанию это OpenRouter по HTTP, как раньше. Переключатель —
`CONSILIUM_PROVIDER`.

## Один раз: токен

Токен выпускается на доверенной машине, где вы залогинены в claude.ai. На
сервере интерактивного входа быть не должно.

```bash
claude setup-token
```

Команда печатает долгоживущий токен. Это секрет уровня API-ключа: списание
идёт по вашей подписке, поэтому утечка означает чужие запросы от вашего имени.

## Один раз: env на сервере

```bash
ssh deploy@203.0.113.10
cd /opt/hedge1
nano .env
```

Дописать:

```
CONSILIUM_PROVIDER=claude_cli
CLAUDE_CODE_OAUTH_TOKEN=<токен из setup-token>
CONSILIUM_COORDINATOR_MODEL=claude-opus-4-8
CONSILIUM_ANALYST_MODEL=claude-opus-4-8
CONSILIUM_CRITIC_MODEL=claude-opus-4-8
```

Имена моделей здесь — аргумент `--model` для CLI, а не слаги OpenRouter.
Обратно на OpenRouter: `CONSILIUM_PROVIDER=openrouter` и слаги провайдера в
трёх полях модели.

```bash
chmod 600 .env
```

## Каждый деплой

```bash
cd /opt/hedge1
make deploy
```

`make deploy` тянет `main`, пересобирает образы, накатывает миграции и бьёт в
`/api/health`. Это тот же `make update-prod`, отдельное имя нужно, чтобы CI
звал стабильную цель.

Проверка, что транспорт живой:

```bash
make claude-check
```

Три шага: бинарь на месте, `claude auth status` отвечает `"loggedIn": true`,
и реальный вызов `claude -p` возвращает `is_error: false`. Любой шаг падает —
падает и цель.

## Автодеплой после push

Workflow `deploy` запускается после зелёного `ci` на `main` и делает по SSH то
же самое: `make deploy`, затем `make claude-check`.

Четыре секрета в Settings → Secrets and variables → Actions:

| Секрет | Значение |
|---|---|
| `DEPLOY_HOST` | `203.0.113.10` |
| `DEPLOY_USER` | `deploy` |
| `DEPLOY_SSH_KEY` | приватный ключ, публичная половина которого лежит в `~/.ssh/authorized_keys` у `deploy` |
| `DEPLOY_PATH` | `/opt/hedge1` |

Ключ выпускается отдельный, только под деплой:

```bash
ssh-keygen -t ed25519 -C "github-actions-deploy" -f ~/.ssh/hedge1_deploy -N ""
ssh-copy-id -i ~/.ssh/hedge1_deploy.pub deploy@203.0.113.10
```

В секрет кладётся содержимое `~/.ssh/hedge1_deploy` целиком, вместе со
строками `BEGIN` и `END`.

Прикладные секреты в CI не попадают: `.env` на сервере остаётся единственным
местом, где лежат ключи и токен.

## Что меняется в образе

`backend/Dockerfile` ставит нативный бинарь Claude Code в `/usr/local/bin/claude`
на стадии runtime. Node для этого не нужен. Отключается сборочным аргументом:

```bash
docker compose build --build-arg INSTALL_CLAUDE_CLI=false hedge1-web
```

Следствие, о котором стоит помнить: контейнер получает право запускать внешний
бинарь с доступом в сеть — поверхность, которой у сервиса раньше не было. Образ
один на web, cli, scheduler и reconciler, так что бинарь появляется во всех
четырёх.

## Если консилиум замолчал

Место, чей вызов CLI упал, возвращает `None`, и модератор продолжает круг без
него — тик не падает. В логах это видно так:

```bash
make logs | grep "claude cli"
```

`claude cli exited N` со стороны stderr — обычно кончился лимит подписки или
протух токен. `claude cli prompt cache read=0 written=NNNN` на каждом ходу
подряд означает, что сессия не переиспользуется и разговор стоит вдесятеро
дороже, чем должен.
