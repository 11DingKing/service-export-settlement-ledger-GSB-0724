#!/usr/bin/env bash
# Container entrypoint: run migrations, optionally seed, then exec the CMD.
set -euo pipefail

echo "[entrypoint] running database migrations..."
alembic upgrade head

if [ "${SEED_ON_START:-false}" = "true" ]; then
  echo "[entrypoint] seeding data..."
  python -m app.seed
fi

echo "[entrypoint] starting: $*"
exec "$@"
