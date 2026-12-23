import logging
import tempfile
import time
import uuid
from collections.abc import Callable
from itertools import accumulate
from pathlib import Path

import redis
from copilot_core.cloning import ClonedRepo, CloneError, clone_repo
from copilot_core.config import get_settings
from copilot_core.db import get_session_factory
from copilot_core.embeddings import EMBEDDING_MODEL, Embedder, EmbeddingError, GeminiEmbedder
from copilot_core.files import SourceFile, read_sources
from copilot_core.models import File, IndexJob, JobStatus, Repo, RepoStatus
from sqlalchemy import select
from sqlalchemy.orm import Session

from copilot_worker.embedding_cache import EmbeddingCache
from copilot_worker.store import IndexedFile, index_file, replace_index

logger = logging.getLogger(__name__)


class IndexingError(Exception):
    """A failure with a message that is safe to show to the user."""


def _clone(url: str, dest: Path) -> ClonedRepo:
    return clone_repo(url, dest, timeout=get_settings().clone_timeout_seconds)


def _default_embedder() -> Embedder | None:
    key = get_settings().gemini_api_key
    if not key:
        logger.warning("GEMINI_API_KEY is not set: indexing without semantic search")
    return GeminiEmbedder(key) if key else None


def run_index_job(
    job_id: uuid.UUID,
    clone: Callable[[str, Path], ClonedRepo] = _clone,
    get_embedder: Callable[[], Embedder | None] = _default_embedder,
) -> None:
    """Run one job. Safe to call twice: a finished job is skipped, an interrupted one restarts."""
    with get_session_factory()() as session:
        job = session.get(IndexJob, job_id)
        if job is None or job.status in (JobStatus.DONE, JobStatus.FAILED):
            logger.info("Skipping job %s: missing or already finished", job_id)
            return
        repo = session.get_one(Repo, job.repo_id)
        job.status = JobStatus.RUNNING
        job.files_done = 0
        repo.status = RepoStatus.INDEXING
        session.commit()

        try:
            _index(session, repo, job, clone, get_embedder())
        except Exception as exc:
            session.rollback()
            expected = isinstance(exc, (CloneError, EmbeddingError, IndexingError))
            job.status = JobStatus.FAILED
            job.error = str(exc) if expected else "Unexpected error; see logs"
            # A failed re-index leaves the previous index in place, and still usable.
            has_index = session.scalar(select(File.id).where(File.repo_id == repo.id).limit(1))
            repo.status = RepoStatus.READY if has_index else RepoStatus.FAILED
            session.commit()
            if not expected:
                raise
            logger.warning("Indexing %s failed: %s", repo.name, exc)


def _index(
    session: Session,
    repo: Repo,
    job: IndexJob,
    clone: Callable[[str, Path], ClonedRepo],
    embedder: Embedder | None,
) -> None:
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="copilot-") as tmp:
        cloned = clone(repo.url, Path(tmp) / "repo")
        sources = _read(cloned)
    job.commit_sha = cloned.commit_sha
    job.files_total = len(sources)
    session.commit()

    chunking = get_settings().chunking
    files = [index_file(source, chunking) for source in sources]
    vectors = _embed(session, job, files, embedder, started) if embedder is not None else None

    replace_index(session, repo.id, files, vectors)
    job.files_done = job.files_total
    job.status = JobStatus.DONE
    repo.last_commit_sha = cloned.commit_sha
    repo.default_branch = cloned.default_branch
    repo.embedding_model = EMBEDDING_MODEL if embedder is not None else None
    repo.status = RepoStatus.READY
    session.commit()
    logger.info(
        "Indexed %s at %s: %d files, %d chunks in %.1fs",
        repo.name,
        job.commit_sha,
        len(files),
        sum(len(file.chunks) for file in files),
        time.monotonic() - started,
    )


def _read(cloned: ClonedRepo) -> list[SourceFile]:
    settings = get_settings()
    sources = read_sources(cloned.path, cloned.files, max_bytes=settings.max_file_bytes)
    if not sources:
        raise IndexingError("No supported source files found in this repo")
    if len(sources) > settings.max_files:
        raise IndexingError(
            f"This repo has {len(sources)} source files; the limit is {settings.max_files}"
        )
    return sources


def _embed(
    session: Session, job: IndexJob, files: list[IndexedFile], embedder: Embedder, started: float
) -> list[list[float]]:
    """Embed every chunk, recording how many files are finished after each batch."""
    settings = get_settings()
    texts = [text for file in files for text in file.embedding_texts()]
    file_ends = list(accumulate(len(file.chunks) for file in files))
    vectors: list[list[float]] = []
    with redis.Redis.from_url(settings.redis_url) as client:
        for batch in EmbeddingCache(embedder, client).embed(texts):
            vectors += batch
            job.files_done = sum(end <= len(vectors) for end in file_ends)
            session.commit()
            if (
                len(vectors) < len(texts)
                and time.monotonic() - started > settings.index_timeout_seconds
            ):
                raise EmbeddingError(
                    "Indexing took too long, probably because of rate limits. "
                    "Try again to continue where it stopped."
                )
    return vectors
