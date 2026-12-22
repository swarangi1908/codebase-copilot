import logging
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path

from copilot_core.cloning import ClonedRepo, CloneError, clone_repo
from copilot_core.config import get_settings
from copilot_core.db import get_session_factory
from copilot_core.models import IndexJob, JobStatus, Repo, RepoStatus

logger = logging.getLogger(__name__)


def _clone(url: str, dest: Path) -> ClonedRepo:
    return clone_repo(url, dest, timeout=get_settings().clone_timeout_seconds)


def run_index_job(job_id: uuid.UUID, clone: Callable[[str, Path], ClonedRepo] = _clone) -> None:
    """Run one job. Safe to call twice: a finished job is skipped, an interrupted one restarts."""
    with get_session_factory()() as session:
        job = session.get(IndexJob, job_id)
        if job is None or job.status in (JobStatus.DONE, JobStatus.FAILED):
            logger.info("Skipping job %s: missing or already finished", job_id)
            return
        repo = session.get_one(Repo, job.repo_id)
        job.status = JobStatus.RUNNING
        repo.status = RepoStatus.INDEXING
        session.commit()

        try:
            with tempfile.TemporaryDirectory(prefix="copilot-") as tmp:
                cloned = clone(repo.url, Path(tmp) / "repo")
                # Week 2: filter, parse, chunk and embed the files here, while the clone exists.
            job.commit_sha = repo.last_commit_sha = cloned.commit_sha
            job.files_total = cloned.file_count
            repo.default_branch = cloned.default_branch
            job.status = JobStatus.DONE
            repo.status = RepoStatus.CLONED
            session.commit()
            logger.info("Cloned %s at %s (%d files)", repo.name, job.commit_sha, job.files_total)
        except Exception as exc:
            session.rollback()
            job.status = JobStatus.FAILED
            repo.status = RepoStatus.FAILED
            job.error = str(exc) if isinstance(exc, CloneError) else "Unexpected error; see logs"
            session.commit()
            if not isinstance(exc, CloneError):
                raise
            logger.warning("Clone of %s failed: %s", repo.name, exc)
