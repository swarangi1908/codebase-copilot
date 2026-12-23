#!/usr/bin/env bash
# Adds a real repo through a running stack and waits for the worker to index it.
# Usage: infra/smoke.sh [base-url]
set -euo pipefail
base="${1:-http://localhost:8080}"
field() { python3 -c "import json,sys; d=json.load(sys.stdin); print(d['$1']['$2'])"; }

id=$(curl -fsS "$base/api/repos" -H 'Content-Type: application/json' \
  -d '{"url": "https://github.com/pallets/itsdangerous"}' | field repo id)

for _ in $(seq 300); do
  body=$(curl -fsS "$base/api/repos/$id")
  status=$(field latest_job status <<<"$body")
  case "$status" in
    done)
      repo_status=$(field repo status <<<"$body")
      files_done=$(field latest_job files_done <<<"$body")
      if [[ "$repo_status" == ready && "$files_done" -gt 0 ]]; then echo "OK: $body"; exit 0; fi
      echo "NOT INDEXED: $body"; exit 1 ;;
    failed) echo "FAILED: $body"; exit 1 ;;
  esac
  sleep 1
done
echo "Timed out: $body"
exit 1
