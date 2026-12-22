#!/usr/bin/env bash
# Adds a real repo through a running stack and waits for the worker to clone it.
# Usage: infra/smoke.sh [base-url]
set -euo pipefail
base="${1:-http://localhost:8080}"
field() { python3 -c "import json,sys; d=json.load(sys.stdin); print(d['$1']['$2'])"; }

id=$(curl -fsS "$base/api/repos" -H 'Content-Type: application/json' \
  -d '{"url": "https://github.com/pallets/itsdangerous"}' | field repo id)

for _ in $(seq 60); do
  body=$(curl -fsS "$base/api/repos/$id")
  status=$(field latest_job status <<<"$body")
  case "$status" in
    done) echo "OK: $body"; exit 0 ;;
    failed) echo "FAILED: $body"; exit 1 ;;
  esac
  sleep 1
done
echo "Timed out: $body"
exit 1
