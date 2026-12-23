# Codebase Copilot

A web app and MCP server that index a GitHub repository and answer questions about it, citing the
exact files and lines used.

**Status: week 3 of 5.** Through the API you can index a public repo, search it, and ask questions
that get streamed, cited answers. The chat interface and the MCP server come next.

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

For answers and semantic search, copy `.env.example` to `.env` and add a free
[Gemini API key](https://aistudio.google.com) first. Without one, you get keyword and
symbol search only. Google may use free-tier requests to improve its products, so only index public
code.

Then, in a second terminal, index a real repo through the whole stack:

```bash
./infra/smoke.sh
```

Then ask it something, using the repo id that the smoke test printed:

```bash
curl -N http://localhost:8080/api/repos/<id>/ask -H 'Content-Type: application/json' \
  -d '{"question": "Where is the signature checked?"}'
```

The free tier embeds about 100 chunks a minute, so a small library takes a minute or two and a large
repo can take much longer. Vectors are cached in Redis for 30 days: a retry continues where it
stopped, and a re-index only embeds what changed.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/repos` | Add a repo by URL and index it |
| GET | `/api/repos/{id}` | The repo and its latest job |
| GET | `/api/repos/{id}/jobs/latest` | Indexing progress: `files_done` of `files_total` |
| POST | `/api/repos/{id}/reindex` | Index the latest commit |
| GET | `/api/repos/{id}/search?q=&mode=` | Search results; mode is `hybrid`, `vector`, `keyword` or `symbol` |
| POST | `/api/repos/{id}/ask` | Ask a question; the answer streams back as server-sent events |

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
packages/core/     Shared Python: settings, models, indexing, search, agent
evals/             Question set and runner (week 5)
infra/             Dockerfiles, Compose services, smoke test
```

## Safety

The worker only reads repository code. It never runs, installs or builds anything from it. Only
`https://github.com/owner/name` URLs are accepted, git hooks are disabled, and symlinks are checked
out as plain files.
