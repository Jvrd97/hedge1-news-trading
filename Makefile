# hedge1 — developer convenience Makefile.
# Targets that wrap docker compose use `--env-file ops/.env` so the same
# variables seed the compose file and the running containers.

ENV_FILE := ops/.env
COMPOSE  := docker compose --env-file $(ENV_FILE)

.PHONY: help up down restart logs migrate sync test lint typecheck rebuild clean ps

help:  ## Show this help.
	@awk 'BEGIN{FS=":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

up:  ## Start postgres + hedge1-web + frontend (detached). Migrations run automatically.
	$(COMPOSE) up -d postgres hedge1-web frontend

down:  ## Stop and remove containers (data volumes preserved).
	$(COMPOSE) down

restart:  ## Restart hedge1-web only (e.g. after env change).
	$(COMPOSE) restart hedge1-web

logs:  ## Tail hedge1-web logs.
	$(COMPOSE) logs -f hedge1-web

ps:  ## Show running services.
	$(COMPOSE) ps

migrate:  ## Run alembic upgrade head against the live postgres container.
	$(COMPOSE) --profile cli run --rm hedge1-cli alembic upgrade head

sync:  ## Trigger Capital.com account sync (slice 4a verification).
	$(COMPOSE) --profile cli run --rm hedge1-cli python -m src.cli.main sync-account

test:  ## Run backend test suite (testcontainers Postgres on host).
	cd backend && uv run pytest -q

lint:  ## ruff check + mypy --strict on backend.
	cd backend && uv run ruff check src tests && uv run mypy --strict src

typecheck:  ## Frontend tsc --noEmit.
	cd frontend && bun run typecheck

rebuild:  ## Rebuild hedge1-web image without cache (after Dockerfile / deps change).
	$(COMPOSE) build --no-cache hedge1-web

clean:  ## Stop and remove volumes (DESTROYS database).
	$(COMPOSE) down -v
