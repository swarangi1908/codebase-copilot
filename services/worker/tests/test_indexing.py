import subprocess
from functools import partial
from pathlib import Path

import pytest
from copilot_core.cloning import CloneError, clone_repo
from copilot_core.models import IndexJob, JobStatus, Repo, RepoStatus
from copilot_worker.indexing import run_index_job
from sqlalchemy.orm import Session

clone_local = partial(clone_repo, timeout=30, allowed_protocol="file")


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A small local git repo, so tests never need the network."""
    path = tmp_path / "source"
    path.mkdir()
    (path / "main.py").write_text("print('hi')\n")
    (path / "escape").symlink_to("/etc/passwd")
    for args in (
        ["init", "-qb", "trunk"],
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "init"],
    ):
        subprocess.run(["git", *args], cwd=path, check=True)
    return path


def make_job(session: Session, url: str) -> tuple[Repo, IndexJob]:
    repo = Repo(url=url, name="local/source")
    session.add(repo)
    session.flush()
    job = IndexJob(repo_id=repo.id)
    session.add(job)
    session.commit()
    return repo, job


def test_job_clones_and_records_the_commit(session: Session, source: Path) -> None:
    repo, job = make_job(session, source.as_uri())
    run_index_job(job.id, clone=clone_local)
    session.refresh(repo)
    session.refresh(job)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    assert (job.status, job.commit_sha, job.files_total) == (JobStatus.DONE, head, 2)
    assert (repo.status, repo.last_commit_sha) == (RepoStatus.CLONED, head)
    assert repo.default_branch == "trunk"


def test_missing_repo_fails_with_a_message(session: Session, tmp_path: Path) -> None:
    repo, job = make_job(session, (tmp_path / "missing").as_uri())
    run_index_job(job.id, clone=clone_local)
    session.refresh(repo)
    session.refresh(job)
    assert (job.status, repo.status) == (JobStatus.FAILED, RepoStatus.FAILED)
    assert job.error


def test_finished_job_is_not_run_again(session: Session) -> None:
    _, job = make_job(session, "https://github.com/a/b")
    job.status = JobStatus.DONE
    session.commit()

    def must_not_run(url: str, dest: Path):  # type: ignore[no-untyped-def]
        raise AssertionError("cloned again")

    run_index_job(job.id, clone=must_not_run)


def test_symlinks_are_not_followed(source: Path, tmp_path: Path) -> None:
    cloned = clone_local(source.as_uri(), tmp_path / "out")
    assert not (cloned.path / "escape").is_symlink()


def test_only_https_is_allowed_by_default(source: Path, tmp_path: Path) -> None:
    with pytest.raises(CloneError):
        clone_repo(source.as_uri(), tmp_path / "out", timeout=30)
