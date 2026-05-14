#!/bin/sh
# hedge1-web entrypoint: run pending Alembic migrations, then exec the CMD.
# Idempotent — Alembic skips revisions already applied.
# hedge1-cli compose service overrides `entrypoint: []` so this is bypassed for one-shot CLI calls.
set -e

echo "[entrypoint] alembic upgrade head"
alembic upgrade head
echo "[entrypoint] starting: $*"
exec "$@"
