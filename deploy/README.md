# deploy/ — скрипты для прода

Три файла, две фазы.

## Фаза 1: один раз на новом сервере

```bash
# С локалки — отправить bootstrap на сервер и запустить под root
scp deploy/bootstrap.sh root@203.0.113.10:/tmp/
ssh root@203.0.113.10 'bash /tmp/bootstrap.sh'
```

Перед запуском поправь в `bootstrap.sh` переменную `REPO_URL` на свой git URL.

Что делает:
- ставит Docker + compose plugin
- создаёт `deploy` юзера с docker+sudo правами
- копирует SSH-ключи на `deploy`
- клонирует репу в `/opt/hedge1`
- отключает root SSH и password auth
- открывает UFW (22/80/443/8000/3000)
- настраивает ротацию docker логов

После этого:
```bash
ssh deploy@203.0.113.10
cd /opt/hedge1
cp .env.example .env
nano .env          # вставить секреты (OPENAI_API_KEY, CAPITAL_COM_*, и т.д.)
chmod 600 .env
```

## Фаза 2: каждый деплой

**Шаг 1 — с локалки, подключиться:**

```bash
./deploy/connect.sh
```

Перед первым запуском поправь `SSH_KEY` если ключ лежит не в `~/.ssh/id_ed25519`.

**Шаг 2 — на сервере, запустить деплой:**

```bash
cd /opt/hedge1
./deploy/server-deploy.sh
```

Что делает:
1. `git pull --ff-only origin main`
2. проверяет что `.env` на месте
3. `docker compose up -d --build --remove-orphans`
4. `alembic upgrade head`
5. `curl /api/health` — smoke test

Падает на любом красном шаге, оставляя стек в предыдущем рабочем состоянии (если только build не прошёл частично).

## Переменные, которые меняешь

| Файл | Переменная | Зачем |
|------|-----------|-------|
| `connect.sh` | `SERVER_IP` | если переедешь на другой хост |
| `connect.sh` | `SSH_KEY` | путь к твоему приватному ключу |
| `bootstrap.sh` | `REPO_URL` | git URL твоей репы |
| `server-deploy.sh` | `BRANCH` | если деплоишь не из main |
| `server-deploy.sh` | `COMPOSE_FILES` | когда добавишь `docker-compose.prod.yml` |

## Типовые проблемы

- **`connect.sh` спрашивает пароль** → одно из трёх:
  1. SSH-ключ не подгрузился — проверь `SSH_KEY` путь в `connect.sh` и `chmod 600 ~/.ssh/id_*`
  2. Ключ не на сервере — Hetzner кладёт ключи только при Create/Rebuild. Сделай Rebuild с выбранным ключом
  3. Ключ называется нестандартно (например `id_ed25519_hedge`) — добавь в `~/.ssh/config`:
     ```
     Host 203.0.113.10
       IdentityFile ~/.ssh/id_ed25519_hedge
     ```
- **`REMOTE HOST IDENTIFICATION HAS CHANGED!`** → это после Rebuild. Лечится: `ssh-keygen -R 203.0.113.10`, потом подключайся заново.
- **`server-deploy.sh` падает на `.env not found`** → создай его (см. Фаза 1).
- **`alembic upgrade head` падает** → миграция конфликтует. SSH в БД, разбирайся: `docker compose exec postgres psql -U hedge1 -d hedge1`.
- **`docker compose: permission denied`** → юзер не в группе docker. Логин/логаут после `usermod -aG docker deploy` (или `newgrp docker`).
- **Health-check падает но контейнер up** → смотри логи: `docker compose logs --tail=100 hedge1-web`.
