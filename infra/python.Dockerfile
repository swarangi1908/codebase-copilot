# One image recipe for every Python service; docker-compose.yml picks the target.
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PATH="/app/.venv/bin:$PATH"
WORKDIR /app
RUN useradd --create-home app
# Third-party packages first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/
COPY services/api/pyproject.toml services/api/
COPY services/worker/pyproject.toml services/worker/
COPY services/mcp/pyproject.toml services/mcp/
RUN uv sync --locked --no-dev --no-install-workspace
COPY packages/core packages/core
COPY services/api services/api
COPY services/worker services/worker
COPY services/mcp services/mcp
RUN uv sync --locked --no-dev

FROM base AS worker
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
USER app
CMD ["celery", "-A", "copilot_worker.app", "worker", "--loglevel=INFO", "--concurrency=2"]

FROM base AS mcp
USER app
CMD ["python", "-m", "copilot_mcp", "--http"]

# Last, because Render builds the last target. It sets PORT.
FROM base AS api
USER app
EXPOSE 8000
CMD ["sh", "-c", "alembic -c packages/core/alembic.ini upgrade head && exec uvicorn copilot_api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
