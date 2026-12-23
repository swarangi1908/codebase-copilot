import logging
import uuid
from collections.abc import Callable, Iterator
from typing import Annotated

import redis
from copilot_core.config import get_settings
from copilot_core.db import get_session_factory
from copilot_core.github import parse_github_url
from copilot_core.models import IndexJob, JobStatus, Repo, RepoStatus
from fastapi import Depends, FastAPI, HTTPException, Response
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from copilot_api.queue import enqueue_index_job
from copilot_api.schemas import JobOut, RepoCreate, RepoOut, RepoWithJob

logger = logging.getLogger(__name__)
app = FastAPI(title="Codebase Copilot")


def get_session() -> Iterator[Session]:
    with get_session_factory()() as session:
        yield session


def get_enqueue() -> Callable[[uuid.UUID], None]:
    return enqueue_index_job


SessionDep = Annotated[Session, Depends(get_session)]
EnqueueDep = Annotated[Callable[[uuid.UUID], None], Depends(get_enqueue)]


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
