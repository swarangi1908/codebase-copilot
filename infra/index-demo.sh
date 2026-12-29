#!/usr/bin/env bash
# Indexes repos from this computer straight into the hosted demo's database.
# Needs DEMO_DATABASE_URL in .env, and the local stack running for its embedding cache.
# Usage: infra/index-demo.sh https://github.com/owner/name [more urls]
set -euo pipefail
cd "$(dirname "$0")/.."
DATABASE_URL=${DEMO_DATABASE_URL:-$(sed -n 's/^DEMO_DATABASE_URL=//p' .env | tr -d "\"'\r")}
if [[ -z "$DATABASE_URL" ]]; then echo "Set DEMO_DATABASE_URL in .env first"; exit 1; fi
if [[ $# -eq 0 ]]; then echo "Usage: $0 <github url> [more urls]"; exit 1; fi
export DATABASE_URL # passed by name below, so the password never shows up in a process list
docker compose run --rm -e DATABASE_URL worker sh -c \
  'alembic -c packages/core/alembic.ini upgrade head && python -m copilot_worker.cli "$@"' index "$@"
