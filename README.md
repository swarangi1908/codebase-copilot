# Codebase Copilot

A web app and MCP server that index a GitHub repository and answer questions about it, citing the
exact files and lines used.

**Status: week 1 of 5.** You can add a public repo through the API, and a background worker clones
it and records its commit. Parsing, search and answers come next.

## Run it

You need Docker. On Windows, use WSL2 and keep this folder inside the Linux filesystem (for example
`~/codebase-copilot`), not under `/mnt/c`.

```bash
docker compose up --build
```

| What | Where |
| --- | --- |
| Web app | http://localhost:8080 |
| API docs | http://localhost:8000/docs |

Then, in a second terminal, clone a real repo through the whole stack:

```bash
./infra/smoke.sh
```

## Develop

You also need [uv](https://docs.astral.sh/uv/) and Node 22. Run each long-running command in its own
terminal, from the repo root:

```bash
docker compose up -d postgres redis
uv sync
uv run alembic -c packages/core/alembic.ini upgrade head
uv run uvicorn copilot_api.main:app --reload
uv run celery -A copilot_worker.app worker --loglevel=INFO
cd apps/web && npm ci && npm run dev    # http://localhost:5173
```

Run the checks that CI runs (PostgreSQL and Redis must be up):

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
cd apps/web && npm run lint && npm test && npm run build
```

After changing `models.py`, create a migration and read it before committing:

```bash
uv run alembic -c packages/core/alembic.ini revision --autogenerate -m "what changed"
```

## Layout

```
apps/web/          React + TypeScript frontend
services/api/      FastAPI app
services/worker/   Celery indexing worker
services/mcp/      MCP server (week 4)
packages/core/     Shared Python: settings, models, migrations, cloning
evals/             Question set and runner (week 5)
infra/             Dockerfiles, Compose services, smoke test
```

## Safety

The worker only reads repository code. It never runs, installs or builds anything from it. Only
`https://github.com/owner/name` URLs are accepted, git hooks are disabled, and symlinks are checked
out as plain files.
