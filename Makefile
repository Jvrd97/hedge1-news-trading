# hedge1 — developer convenience Makefile.
# Targets that wrap docker compose use the same env file so the compose
# substitutions and the running containers see identical values.
#
# ENV_FILE auto-detection order: ops/.env → backend/.env → .env (root).
# Override explicitly with: `make up ENV_FILE=path/to/.env`.

ENV_FILE ?= $(shell \
	if [ -f ops/.env ]; then echo ops/.env; \
	elif [ -f backend/.env ]; then echo backend/.env; \
	elif [ -f .env ]; then echo .env; \
	else echo ops/.env; fi)
COMPOSE  := docker compose --env-file $(ENV_FILE)


.PHONY: help up down restart logs migrate sync test lint typecheck rebuild rebuild-web rebuild-frontend redeploy redeploy-web redeploy-frontend clean ps dev update-prod load-epics

help:  ## Show this help.
	@awk 'BEGIN{FS=":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

up:  ## Start postgres + ollama + hedge1-web + frontend (detached). Migrations run automatically.
	$(COMPOSE) up -d postgres ollama hedge1-web frontend

dev:  ## Run src.web.main:app locally with --reload (needs postgres on localhost:5432 + $(ENV_FILE)).
	@test -f $(ENV_FILE) || { echo "ENV_FILE=$(ENV_FILE) not found — pass ENV_FILE=path/to/.env"; exit 1; }
	set -a && . $(abspath $(ENV_FILE)) && set +a && \
		cd backend && uv run uvicorn src.web.main:app --reload --host 0.0.0.0 --port 8000

down:  ## Stop and remove containers (data volumes preserved).
	$(COMPOSE) down

restart:  ## Restart hedge1-web only (e.g. after env change).
	$(COMPOSE) restart hedge1-web

logs:  ## Tail hedge1-web logs.
	$(COMPOSE) logs -f hedge1-web

ps:  ## Show running services.
	$(COMPOSE) ps

upgrade:  ## Apply pending alembic migrations (runs locally, targets localhost:5432).
	set -a && . $(abspath $(ENV_FILE)) && set +a && \
		cd backend && \
		DATABASE_URL="postgresql+asyncpg://$${POSTGRES_USER:-hedge1}:$${POSTGRES_PASSWORD:-hedge1}@localhost:5432/$${POSTGRES_DB:-hedge1}" \
		uv run alembic upgrade head

migration:  ## Generate alembic revision; file written to backend/alembic/versions/ on disk.
	set -a && . $(abspath $(ENV_FILE)) && set +a && \
		cd backend && \
		DATABASE_URL="postgresql+asyncpg://$${POSTGRES_USER:-hedge1}:$${POSTGRES_PASSWORD:-hedge1}@localhost:5432/$${POSTGRES_DB:-hedge1}" \
		uv run alembic revision --autogenerate -m "$(msg)"

sync:  ## Trigger Capital.com account sync (slice 4a verification).
	$(COMPOSE) --profile cli run --rm hedge1-cli python -m src.cli.main sync-account

test:  ## Run backend test suite (testcontainers Postgres on host).
	cd backend && uv run pytest -q

lint:  ## ruff check + mypy --strict on backend.
	cd backend && uv run ruff check src tests && uv run mypy --strict src

typecheck:  ## Frontend tsc --noEmit.
	cd frontend && bun run typecheck

rebuild:  ## Rebuild hedge1-web + frontend images without cache.
	$(COMPOSE) build --no-cache hedge1-web frontend

rebuild-web:  ## Rebuild only hedge1-web (faster when only Python changed).
	$(COMPOSE) build --no-cache hedge1-web

rebuild-frontend:  ## Rebuild only frontend.
	$(COMPOSE) build --no-cache frontend

redeploy-web:  ## Rebuild hedge1-web image + recreate container (picks up code AND .env).
	$(COMPOSE) build --no-cache hedge1-web
	$(COMPOSE) up -d --force-recreate hedge1-web

redeploy-frontend:  ## Rebuild frontend image + recreate container.
	$(COMPOSE) build --no-cache frontend
	$(COMPOSE) up -d --force-recreate frontend

redeploy:  ## Rebuild + recreate both web and frontend.
	$(COMPOSE) build --no-cache hedge1-web frontend
	$(COMPOSE) up -d --force-recreate hedge1-web frontend

clean:  ## Stop and remove volumes (DESTROYS database).
	$(COMPOSE) down -v

load-epics:  ## Fetch all Capital.com epics + upsert into capital_com_epics (idempotent).
	$(COMPOSE) exec -T hedge1-web python -m src.shared.clients.capital_com.epics

update-prod:  ## Pull main + rebuild + migrate + load epics + smoke test (run ON THE SERVER).
	git pull --ff-only origin main
	$(COMPOSE) up -d --build --remove-orphans
	$(COMPOSE) exec -T hedge1-web alembic upgrade head
	@count=$$($(COMPOSE) exec -T postgres psql -U hedge1 -d hedge1 -tAc "SELECT count(*) FROM capital_com_epics" 2>/dev/null || echo 0); \
		echo "  capital_com_epics rows: $$count"; \
		if [ "$$count" = "0" ]; then \
			echo "  → empty table — running load-epics"; \
			$(MAKE) load-epics || echo "  ⚠ load-epics failed (continuing deploy)"; \
		else \
			echo "  → table populated, skipping load-epics (run 'make load-epics' manually to refresh)"; \
		fi
	@sleep 3
	@curl -fsS http://localhost:8000/api/health > /dev/null && echo "✓ update-prod OK" || (echo "✗ health check failed"; $(COMPOSE) logs --tail=50 hedge1-web; exit 1)


