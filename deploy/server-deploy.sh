#!/usr/bin/env bash
# Run this ON THE SERVER, inside /opt/hedge1, after SSH-ing in.
# Pulls latest main, rebuilds containers, runs migrations, smoke-tests.
#
# Usage:
#   cd /opt/hedge1
#   ./deploy/server-deploy.sh
set -euo pipefail

# ─── Configuration ───────────────────────────────────────────────
BRANCH="main"
WEB_PORT="$(sed -n 's/^WEB_PORT=//p' .env 2>/dev/null | tail -1)"
HEALTH_URL="http://localhost:${WEB_PORT:-8555}/api/health"
COMPOSE_FILES="-f docker-compose.yml"     # add "-f docker-compose.prod.yml" once it exists
# ─────────────────────────────────────────────────────────────────

cd "$(dirname "$0")/.."     # always run from repo root regardless of cwd

echo "→ [1/5] Pulling latest $BRANCH"
git fetch origin
git checkout "$BRANCH"
git pull --ff-only origin "$BRANCH"

echo "→ [2/5] Sanity check: .env present"
if [ ! -f .env ]; then
  echo "✗ .env not found at $(pwd)/.env — create it from .env.example first."
  exit 1
fi

echo "→ [3/5] Rebuilding + restarting containers"
docker compose $COMPOSE_FILES up -d --build --remove-orphans

echo "→ [4/5] Running migrations"
docker compose $COMPOSE_FILES exec -T hedge1-web alembic upgrade head

echo "→ [5/5] Smoke test"
sleep 5
if curl -fsS "$HEALTH_URL" > /dev/null; then
  echo "✓ Deploy OK — $(date)"
  docker compose $COMPOSE_FILES ps
else
  echo "✗ Health check failed. Last 50 lines of hedge1-web:"
  docker compose $COMPOSE_FILES logs --tail=50 hedge1-web
  exit 1
fi
