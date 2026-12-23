import json
import logging
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict
from typing import Annotated, Any

import redis
from copilot_core.agent import Answer, Event, Reset, Token, ToolUse
from copilot_core.chat import ask
from copilot_core.config import get_settings
from copilot_core.db import get_session_factory
from copilot_core.embeddings import Embedder, EmbeddingError, GeminiEmbedder
from copilot_core.github import parse_github_url
from copilot_core.llm import LLM, GeminiLLM, LLMError
from copilot_core.models import Conversation, File, IndexJob, JobStatus, Repo, RepoStatus
from copilot_core.search import SearchMode, search
from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from copilot_api.queue import enqueue_index_job
from copilot_api.schemas import AskRequest, JobOut, RepoCreate, RepoOut, RepoWithJob, SearchHit

logger = logging.getLogger(__name__)
app = FastAPI(title="Codebase Copilot")


def get_session() -> Iterator[Session]:
    with get_session_factory()() as session:
        yield session


def get_enqueue() -> Callable[[uuid.UUID], None]:
    return enqueue_index_job


def get_embedder() -> Embedder | None:
    key = get_settings().gemini_api_key
    # Someone is waiting for this one, so give up on a rate limit quickly.
    return GeminiEmbedder(key, max_wait=5) if key else None


def get_llm() -> LLM | None:
    settings = get_settings()
    models = [name.strip() for name in settings.llm_models.split(",") if name.strip()]
    return GeminiLLM(settings.gemini_api_key, models) if settings.gemini_api_key else None


SessionDep = Annotated[Session, Depends(get_session)]
EnqueueDep = Annotated[Callable[[uuid.UUID], None], Depends(get_enqueue)]
EmbedderDep = Annotated[Embedder | None, Depends(get_embedder)]
LLMDep = Annotated[LLM | None, Depends(get_llm)]


@app.get("/healthz")
def healthz(session: SessionDep, response: Response) -> dict[str, str]:
    checks = {"database": "ok", "redis": "ok"}
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        checks["database"] = "unavailable"
    try:
        with redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=2) as client:
            client.ping()
    except redis.RedisError:
        checks["redis"] = "unavailable"
    healthy = all(value == "ok" for value in checks.values())
    response.status_code = 200 if healthy else 503
    return {"status": "ok" if healthy else "degraded", **checks}


def latest_job(session: Session, repo_id: uuid.UUID) -> IndexJob | None:
    return session.scalar(
        select(IndexJob)
        .where(IndexJob.repo_id == repo_id)
        .order_by(IndexJob.created_at.desc())
        .limit(1)
    )


def to_response(repo: Repo, job: IndexJob | None) -> RepoWithJob:
    return RepoWithJob(
        repo=RepoOut.model_validate(repo),
        latest_job=JobOut.model_validate(job) if job else None,
    )


@app.post("/api/repos", status_code=202)
def add_repo(
    body: RepoCreate, session: SessionDep, enqueue: EnqueueDep, response: Response
) -> RepoWithJob:
    """Add a repo and queue its index job.

    A repo that is already indexed, or being indexed, is returned unchanged (200).
    """
    try:
        parsed = parse_github_url(body.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    session.execute(
        insert(Repo)
        .values(id=uuid.uuid4(), url=parsed.url, name=parsed.name, status=RepoStatus.PENDING)
        .on_conflict_do_nothing(index_elements=[Repo.url])
    )
    # The row lock makes simultaneous requests for one repo take turns.
    repo = session.scalars(select(Repo).where(Repo.url == parsed.url).with_for_update()).one()
    job = latest_job(session, repo.id)
    if repo.status == RepoStatus.READY or is_active(job):
        response.status_code = 200
        return to_response(repo, job)
    return to_response(repo, start_job(session, repo, enqueue))


def is_active(job: IndexJob | None) -> bool:
    return job is not None and job.status in (JobStatus.QUEUED, JobStatus.RUNNING)


def start_job(session: Session, repo: Repo, enqueue: Callable[[uuid.UUID], None]) -> IndexJob:
    """Queue an index job. The caller holds the repo's row lock."""
    previous_status = repo.status
    job = IndexJob(repo_id=repo.id)
    repo.status = RepoStatus.PENDING
    session.add(job)
    # Commit before queueing, or a fast worker could look for a job that is not there yet.
    session.commit()

    try:
        enqueue(job.id)
    except Exception as exc:
        logger.exception("Could not queue job %s", job.id)
        job.status = JobStatus.FAILED
        job.error = "Could not reach the job queue"
        was_ready = previous_status == RepoStatus.READY
        repo.status = RepoStatus.READY if was_ready else RepoStatus.FAILED
        session.commit()
        raise HTTPException(503, "Could not queue the job. Try again shortly.") from exc
    return job


@app.get("/api/repos/{repo_id}")
def get_repo(repo_id: uuid.UUID, session: SessionDep) -> RepoWithJob:
    repo = session.get(Repo, repo_id)
    if repo is None:
        raise HTTPException(404, "Repo not found")
    return to_response(repo, latest_job(session, repo_id))


@app.get("/api/repos/{repo_id}/jobs/latest")
def get_latest_job(repo_id: uuid.UUID, session: SessionDep) -> JobOut:
    """Indexing progress: files_done of files_total."""
    job = latest_job(session, repo_id)
    if job is None:
        raise HTTPException(404, "Repo not found")
    return JobOut.model_validate(job)


@app.post("/api/repos/{repo_id}/reindex", status_code=202)
def reindex(
    repo_id: uuid.UUID, session: SessionDep, enqueue: EnqueueDep, response: Response
) -> RepoWithJob:
    """Index the latest commit. If a job is already active, that one is returned (200)."""
    repo = session.scalars(select(Repo).where(Repo.id == repo_id).with_for_update()).one_or_none()
    if repo is None:
        raise HTTPException(404, "Repo not found")
    job = latest_job(session, repo_id)
    if is_active(job):
        response.status_code = 200
        return to_response(repo, job)
    return to_response(repo, start_job(session, repo, enqueue))


def indexed_repo(session: Session, repo_id: uuid.UUID) -> Repo:
    """A repo that can be searched, which includes one being re-indexed."""
    repo = session.get(Repo, repo_id)
    if repo is None:
        raise HTTPException(404, "Repo not found")
    if session.scalar(select(File.id).where(File.repo_id == repo_id).limit(1)) is None:
        raise HTTPException(409, "This repo is not indexed yet")
    return repo


@app.get("/api/repos/{repo_id}/search")
def search_repo(
    repo_id: uuid.UUID,
    session: SessionDep,
    embedder: EmbedderDep,
    q: Annotated[str, Query(min_length=1, max_length=2000)],
    mode: SearchMode = SearchMode.HYBRID,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[SearchHit]:
    """The raw search results behind an answer."""
    repo = indexed_repo(session, repo_id)
    try:
        results = search(session, repo, q, embedder=embedder, mode=mode, limit=limit)
    except EmbeddingError as exc:
        raise HTTPException(503, str(exc)) from exc
    return [SearchHit.model_validate(result) for result in results]


@app.post("/api/repos/{repo_id}/ask")
def ask_repo(
    repo_id: uuid.UUID, body: AskRequest, session: SessionDep, embedder: EmbedderDep, llm: LLMDep
) -> StreamingResponse:
    """Answer a question as server-sent events.

    `start` (conversation_id), then any number of `tool`, `token` and `reset` (discard the text so
    far), then either `done` (the full answer and its citations) or `error`.
    """
    repo = indexed_repo(session, repo_id)
    if llm is None:
        raise HTTPException(503, "GEMINI_API_KEY is not set")
    if body.conversation_id is None:
        conversation = Conversation(repo_id=repo_id)
        session.add(conversation)
        session.commit()
    else:
        existing = session.get(Conversation, body.conversation_id)
        if existing is None or existing.repo_id != repo_id:
            raise HTTPException(404, "Conversation not found")
        conversation = existing

    def events() -> Iterator[str]:
        yield sse("start", {"conversation_id": str(conversation.id)})
        # The request's own session may be closed by the time this runs.
        with get_session_factory()() as own_session:
            try:
                for event in ask(
                    own_session, repo, conversation, body.question, llm=llm, embedder=embedder
                ):
                    yield to_sse(event)
            except LLMError as exc:
                yield sse("error", {"message": str(exc)})
            except Exception:
                logger.exception("Could not answer a question about %s", repo.name)
                yield sse("error", {"message": "Unexpected error; see logs"})

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


def sse(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


def to_sse(event: Event) -> str:
    match event:
        case Token():
            return sse("token", {"text": event.text})
        case ToolUse():
            return sse("tool", asdict(event))
        case Reset():
            return sse("reset", {})
        case Answer():
            return sse("done", asdict(event))
