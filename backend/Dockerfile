# syntax=docker/dockerfile:1.7
# [review:need-review] security-hardening
# summary: pinned Claude CLI only (Codex dropped), frozen uv sync, non-root runtime user.
# Single image, three runtime variants (CMD-override per compose service):
#   1. hedge1-web        — uvicorn src.web.main:app (default)
#   2. hedge1-cli        — python -m src.cli.main <command>
#   3. hedge1-scheduler  — python -m src.scheduler.main (added in slice #5)
#
# Frontend dist is copied from the frontend Dockerfile so `hedge1-web` can
# serve both /api/* and / from the same FastAPI process.

# --- Stage 1: frontend bundle ------------------------------------------------
FROM oven/bun:1.3-alpine AS frontend-build
WORKDIR /app
COPY frontend/package.json frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY frontend/tsconfig.json frontend/bunfig.toml frontend/components.json frontend/build.ts ./
COPY frontend/styles ./styles
COPY frontend/src ./src
RUN bun run build

# --- Stage 2: python builder (uv) -------------------------------------------
FROM python:3.14-slim AS python-build
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock* backend/README.md ./
RUN uv sync --frozen --no-install-project --no-dev
COPY backend/src ./src
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./alembic.ini
RUN uv sync --frozen --no-dev

# --- Stage 2b: test image ----------------------------------------------------
# The runtime image installs `--no-dev`, so pytest lives nowhere a server can
# reach it: `make test` assumed a workstation with uv on PATH, which the deploy
# host does not have. This variant carries the dev group and the test suite.
#
# The suite drives testcontainers, so the container needs the host's Docker
# socket to start its Postgres as a sibling. See the `test-docker` target.
FROM python-build AS test
COPY backend/tests ./tests
RUN uv sync --frozen
CMD ["uv", "run", "pytest", "-q"]

# --- Stage 3: runtime --------------------------------------------------------
FROM python:3.14-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    FRONTEND_DIST_DIR=/app/frontend_dist
WORKDIR /app

# Claude Code CLI — the only LLM transport (consilium seats, filter). The
# native installer needs no Node runtime. Authentication is NOT baked in: the
# container reads CLAUDE_OAUTH_TOKENS / CLAUDE_CODE_OAUTH_TOKEN at runtime
# (generate one per account with `claude setup-token` on a trusted machine).
ARG INSTALL_CLAUDE_CLI=true
# Pinned: `install.sh` takes the version as its single argument. Bumping it is
# a deliberate image change, never a side effect of an unrelated rebuild.
ARG CLAUDE_CLI_VERSION=2.1.295
ENV CLAUDE_CLI_BINARY=/usr/local/bin/claude \
    DISABLE_AUTOUPDATER=1
# The installer always lands in $HOME/.local (root's, here), which the non-root
# runtime user cannot traverse — so the resolved binary is copied onto PATH and
# root's install tree is dropped. curl stays installed: the native binary is
# not worth risking against an aggressive purge of libcurl and friends.
RUN if [ "$INSTALL_CLAUDE_CLI" = "true" ]; then \
        apt-get update && apt-get install -y --no-install-recommends curl ca-certificates && \
        rm -rf /var/lib/apt/lists/* && \
        curl -fsSL https://claude.ai/install.sh | bash -s "$CLAUDE_CLI_VERSION" && \
        install -m 0755 "$(readlink -f /root/.local/bin/claude)" /usr/local/bin/claude && \
        rm -rf /root/.local /root/.claude /root/.claude.json && \
        /usr/local/bin/claude --version; \
    fi

# Non-root runtime user. HOME must be writable: the Claude Code CLI keeps its
# config and session state under $HOME/.claude.
ARG APP_UID=10001
RUN useradd --create-home --home-dir /home/app --uid "$APP_UID" --shell /usr/sbin/nologin app

COPY --from=python-build /app/.venv /app/.venv
COPY --from=python-build /app/src /app/src
COPY --from=python-build /app/alembic /app/alembic
COPY --from=python-build /app/alembic.ini /app/alembic.ini
COPY --from=frontend-build /app/dist /app/frontend_dist
COPY backend/scripts/entrypoint.sh /app/entrypoint.sh
RUN chmod 0755 /app/entrypoint.sh && chmod -R a+rX /app

USER app
ENV HOME=/home/app

EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["uvicorn", "src.web.main:app", "--host", "0.0.0.0", "--port", "8000"]
