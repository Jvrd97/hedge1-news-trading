# [review:need-review] security-hardening
# summary: `make up` layers docker-compose.dev.yml (docker.sock); deploy targets use the base file only.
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
# Workstation-only stack: adds the docker socket for the dashboard's log viewer.
# Production targets (update-prod / deploy) must keep using $(COMPOSE) alone.
COMPOSE_DEV := $(COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml

# Host port hedge1-web is published on; must match WEB_PORT in $(ENV_FILE).
WEB_PORT ?= $(shell sed -n 's/^WEB_PORT=//p' $(ENV_FILE) 2>/dev/null | tail -1)
WEB_PORT := $(if $(WEB_PORT),$(WEB_PORT),8555)

# Host address it is published on. The health check below has to reach the
# service where compose actually put it: a deployment that names an interface
# (a tailnet address, say) no longer answers on localhost, and curling
# localhost there fails a deploy whose containers are perfectly healthy.
# Same default as compose.
WEB_BIND ?= $(shell sed -n 's/^WEB_BIND=//p' $(ENV_FILE) 2>/dev/null | tail -1)
WEB_BIND := $(if $(WEB_BIND),$(WEB_BIND),127.0.0.1)


.PHONY: help up down restart logs migrate sync test test-docker lint typecheck rebuild rebuild-web rebuild-frontend redeploy redeploy-web redeploy-frontend clean ps dev update-prod load-epics deploy claude-check ship

help:  ## Show this help.
	@awk 'BEGIN{FS=":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

up:  ## Start postgres + hedge1-web + frontend locally (detached, with docker.sock for the log viewer).
	$(COMPOSE_DEV) up -d postgres hedge1-web frontend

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

test:  ## Run backend test suite (needs uv on PATH — workstation only).
	cd backend && uv run pytest -q

test-docker:  ## Run the suite inside a container (use this on the deploy host).
	docker build --target test -f backend/Dockerfile -t hedge1-test .
	# testcontainers starts Postgres as a sibling container, so the suite needs
	# the host's Docker socket. --network host lets it reach the mapped port
	# without host.docker.internal, which Linux does not provide by default.
	docker run --rm --network host \
		-v /var/run/docker.sock:/var/run/docker.sock \
		-e TESTCONTAINERS_RYUK_DISABLED=true \
		hedge1-test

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
	@curl -fsS http://$(WEB_BIND):$(WEB_PORT)/api/health > /dev/null && echo "✓ update-prod OK" || (echo "✗ health check failed at http://$(WEB_BIND):$(WEB_PORT)"; $(COMPOSE) logs --tail=50 hedge1-web; exit 1)

deploy:  ## Alias for update-prod — the one command CI runs over SSH.
	$(MAKE) update-prod

claude-check:  ## Verify the Claude CLI inside hedge1-web is installed AND authenticated.
	@echo "→ binary"
	@$(COMPOSE) exec -T hedge1-web claude --version
	@echo "→ auth"
	@$(COMPOSE) exec -T hedge1-web claude auth status \
		| grep -q '"loggedIn": true' \
		&& echo "  ✓ authenticated" \
		|| { echo "  ✗ not authenticated — set CLAUDE_CODE_OAUTH_TOKEN in $(ENV_FILE) and re-run 'make up'"; exit 1; }
	@echo "→ round trip"
	@$(COMPOSE) exec -T hedge1-web claude -p "reply with the single word OK" \
		--output-format json --tools "" --disable-slash-commands \
		--setting-sources "" --strict-mcp-config \
		--system-prompt "Answer in one word." \
		--model "$${CONSILIUM_CRITIC_MODEL:-claude-opus-4-8}" \
		| grep -q '"is_error":false' \
		&& echo "  ✓ CLI round trip OK" \
		|| { echo "  ✗ CLI call failed"; exit 1; }

ship:  ## Проверки -> AI-сообщение коммита -> commit -> push (обёртка над ai-commit).
	@command -v ai-commit >/dev/null 2>&1 \
		|| { echo "✗ ai-commit не найден в PATH (ожидается ~/.local/bin/ai-commit)"; exit 1; }
	@echo "→ линт и типы"
	@echo "  push в main запускает workflow deploy — красный CI дешевле поймать здесь"
	@$(MAKE) lint
	@echo "→ в коммит уйдёт:"
	@git add -An | sed 's/^/    /' | head -40
	@count=$$(git add -An | wc -l | tr -d " "); \
		echo "  всего файлов: $$count"; \
		if [ "$$count" -gt 300 ]; then \
			echo "✗ подозрительно много — проверь .gitignore, ai-commit делает git add -A"; \
			exit 1; \
		fi
	@branch=$$(git rev-parse --abbrev-ref HEAD); \
		if [ "$$branch" = "main" ]; then \
			echo "→ ветка main: push развернёт прод через workflow deploy"; \
		fi
	ai-commit
