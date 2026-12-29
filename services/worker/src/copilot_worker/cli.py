"""Index repos right here, without the queue: python -m copilot_worker.cli <url> [<url> ...]

This is how the hosted demo gets its repos, since free hosting has no background workers.
"""

import logging
import sys
import uuid

from copilot_core.db import get_session_factory
from copilot_core.github import parse_github_url
from copilot_core.models import IndexJob, JobStatus, Repo
from sqlalchemy import select

from copilot_worker.indexing import run_index_job


def index_now(url: str) -> IndexJob:
    parsed = parse_github_url(url)
    with get_session_factory()() as session:
        repo = session.scalar(select(Repo).where(Repo.url == parsed.url))
        if repo is None:
            repo = Repo(id=uuid.uuid4(), url=parsed.url, name=parsed.name)
            session.add(repo)
            session.flush()
        # An interrupted run leaves its job active; carry on with that one.
        job = session.scalar(
            select(IndexJob).where(
                IndexJob.repo_id == repo.id,
                IndexJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
            )
        )
        if job is None:
            job = IndexJob(repo_id=repo.id)
            session.add(job)
        session.commit()
        run_index_job(job.id)
        session.refresh(job)
        return job


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    failed = 0
    for url in sys.argv[1:]:
        job = index_now(url)
        print(f"{url}: {job.status}{f' ({job.error})' if job.error else ''}")
        failed += job.status != JobStatus.DONE
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
