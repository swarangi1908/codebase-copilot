# Codebase Copilot

A web app and MCP server that index a GitHub repository and answer questions about it, citing the
exact files and lines used.

**Status: week 4 of 5.** Add a public repo in the web app, ask questions, and click a citation to see
the exact lines. Claude and IDEs can use the same tools through MCP. Measured evals come next.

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
| MCP server | http://localhost:8001/mcp ([setup for Claude Desktop](services/mcp/README.md)) |

For answers and semantic search, copy `.env.example` to `.env` and add a free
[Gemini API key](https://aistudio.google.com) first. Without one, you get keyword and
symbol search only. Google may use free-tier requests to improve its products, so only index public
code.

Then, in a second terminal, index a real repo through the whole stack:

```bash
./infra/smoke.sh
```

The free tier embeds about 100 chunks a minute, so a small library takes a minute or two and a large
repo can take much longer. Vectors are cached in Redis for 30 days: a retry continues where it
stopped, and a re-index only embeds what changed.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/repos` | Add a repo by URL and index it |
| GET | `/api/repos` | Every repo with its latest job |
| GET | `/api/repos/{id}` | The repo and its latest job |
| GET | `/api/repos/{id}/jobs/latest` | Indexing progress: `files_done` of `files_total` |
| POST | `/api/repos/{id}/reindex` | Index the latest commit |
| GET | `/api/repos/{id}/search?q=&mode=` | Search results; mode is `hybrid`, `vector`, `keyword` or `symbol` |
| POST | `/api/repos/{id}/ask` | Ask a question; the answer streams back as server-sent events |

| GET | `/api/repos/{id}/files?path=` | A file for the code viewer; `start` and `end` pick lines |
| GET | `/api/repos/{id}/symbols?name=` | Find functions and classes by name |

`ask` sends `start` (with a `conversation_id` to pass back for follow-up questions), then `tool`,
`token` and `reset` (discard the text so far) as it works, and ends with `done` or `error`.

## How indexing works

1. **Filter.** Vendored folders, lockfiles, binaries, minified files and files over 500 KB are skipped.
2. **Parse.** tree-sitter finds the functions, classes and methods in Python, TypeScript and
   JavaScript. Other text files, such as Markdown and YAML, are split by size.
3. **Chunk.** Each function or method is one chunk; very long ones are cut between blocks. Set
   `CHUNKING=fixed` for fixed-size windows, the baseline for the week 5 comparison.
4. **Link.** Calls and imports are matched to symbols by name. There is no type checker, so an
   ambiguous call keeps its name but gets no link.
5. **Store.** The new index replaces the old one in a single transaction, so a failed re-index leaves
   the old one working.

## How answering works

1. **Search.** Vector, keyword and symbol-name results are merged with Reciprocal Rank Fusion.
2. **Look further.** The model can call `search_code`, `get_symbol`, `read_file`, `find_callers` and
   `list_dir`, for at most six turns. They only read this repo's index.
3. **Check citations.** While the answer streams, each `[path:start-end]` is checked against the
   lines the model was shown. Unseen or invented ones are removed. This proves that the lines exist
   and were read, not that they support the claim; the week 5 evals measure that.
4. **Record.** Each question's tool calls, tokens, time and paid-tier cost go in `query_traces`.

`LLM_MODELS` in `.env` lists the Gemini models to try, in order.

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
npm run e2e    # needs the Docker stack, and `npx playwright install chromium` once
```

After changing `models.py`, create a migration and read it before committing:

```bash
uv run alembic -c packages/core/alembic.ini revision --autogenerate -m "what changed"
```

## Host the demo for free

`render.yaml` describes the live demo: the web app and API on Render, PostgreSQL on Neon and Redis on
Upstash. Visitors can only ask about repos you have indexed, with a limit per visitor and per day.

1. In Render, choose **New > Blueprint** and pick this repo. It asks for three secrets:
   `DATABASE_URL` (Neon's direct connection string), `REDIS_URL` (Upstash's `rediss://` address) and
   `GEMINI_API_KEY`. If Render changes a service's address because the name is taken, update
   `WEB_ORIGIN` and `VITE_API_URL` in `render.yaml`.
2. Add the same Neon string to `.env` as `DEMO_DATABASE_URL`, then index a repo from your computer,
   because free hosting has no background workers:

   ```bash
   ./infra/index-demo.sh https://github.com/pallets/itsdangerous
   ```

Pushes to `main` deploy once GitHub Actions passes. The API sleeps after 15 quiet minutes and takes
about a minute to wake.

## Layout

```
apps/web/          React + TypeScript frontend
services/api/      FastAPI app
services/worker/   Celery indexing worker
services/mcp/      MCP server for Claude and IDEs
packages/core/     Shared Python: settings, models, indexing, search, agent
evals/             Question set and runner (week 5)
infra/             Dockerfiles, Compose services, smoke test
```

## Safety

The worker only reads repository code. It never runs, installs or builds anything from it. Only
`https://github.com/owner/name` URLs are accepted, git hooks are disabled, and symlinks are checked
out as plain files.
