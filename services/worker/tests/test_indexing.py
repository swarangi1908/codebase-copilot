import subprocess
from functools import partial
from pathlib import Path

import pytest
import redis
from copilot_core.cloning import CloneError, clone_repo
from copilot_core.config import get_settings
from copilot_core.embeddings import EMBEDDING_DIMENSIONS, EmbeddingError
from copilot_core.models import Chunk, Edge, File, IndexJob, JobStatus, Repo, RepoStatus, Symbol
from copilot_worker.indexing import run_index_job
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

clone_local = partial(clone_repo, timeout=30, allowed_protocol="file")


@pytest.fixture(autouse=True)
def empty_cache() -> None:
    with redis.Redis.from_url(get_settings().redis_url) as client:
        for key in client.scan_iter("embedding:test-*"):
            client.delete(key)


@pytest.fixture(autouse=True)
def test_cache_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep fake vectors away from real ones in a developer's Redis."""
    monkeypatch.setattr("copilot_worker.embedding_cache.EMBEDDING_MODEL", "test-model")


class FakeEmbedder:
    def __init__(self, fail_on: str | None = None) -> None:
        self.texts: list[str] = []
        self.fail_on = fail_on

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self.fail_on and any(self.fail_on in text for text in texts):
            raise EmbeddingError("quota is used up")
        self.texts += texts
        return [[1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1) for _ in texts]


def commit(path: Path) -> str:
    for args in (
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "change"],
    ):
        subprocess.run(["git", *args], cwd=path, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=path, text=True).strip()


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A small local git repo, so tests never need the network."""
    path = tmp_path / "source"
    path.mkdir()
    (path / "auth.py").write_text(
        "def validate_token(token):\n"
        '    """Check a token."""\n'
        "    return bool(token)\n"
        "\n\n"
        "class Session:\n"
        "    def open(self, token):\n"
        "        return validate_token(token)\n"
    )
    (path / "README.md").write_text("# Demo\n")
    (path / "logo.png").write_bytes(b"\x89PNG\0")
    (path / "escape.py").symlink_to("/etc/passwd")
    subprocess.run(["git", "init", "-qb", "trunk"], cwd=path, check=True)
    commit(path)
    return path


def make_job(session: Session, url: str, repo: Repo | None = None) -> tuple[Repo, IndexJob]:
    if repo is None:
        repo = Repo(url=url, name="local/source")
        session.add(repo)
        session.flush()
    job = IndexJob(repo_id=repo.id)
    session.add(job)
    session.commit()
    return repo, job


def run(session: Session, repo: Repo, job: IndexJob, embedder: FakeEmbedder | None) -> None:
    run_index_job(job.id, clone=clone_local, get_embedder=lambda: embedder)
    session.refresh(repo)
    session.refresh(job)


def test_job_builds_a_searchable_index(session: Session, source: Path) -> None:
    repo, job = make_job(session, source.as_uri())
    run(session, repo, job, FakeEmbedder())
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    # escape.py is checked out as text holding the link target, never the target's content.
    assert (job.status, job.commit_sha, job.files_done, job.files_total) == ("done", head, 3, 3)
    assert (repo.status, repo.last_commit_sha, repo.default_branch) == ("ready", head, "trunk")
    assert repo.embedding_model

    query = func.to_tsquery("english", "validatetoken")
    found = session.scalars(select(Chunk).where(Chunk.tsv.op("@@")(query))).all()
    assert {(chunk.start_line, chunk.end_line) for chunk in found} == {(1, 3), (7, 8)}
    assert all(chunk.embedding is not None for chunk in session.scalars(select(Chunk)))

    caller = aliased(Symbol)
    callee = aliased(Symbol)
    calls = session.execute(
        select(caller.name, callee.name, Edge.line)
        .join(caller, Edge.src_symbol_id == caller.id)
        .join(callee, Edge.dst_symbol_id == callee.id)
    ).all()
    assert [tuple(row) for row in calls] == [("open", "validate_token", 8)]


def test_symlink_targets_are_never_indexed(session: Session, source: Path) -> None:
    repo, job = make_job(session, source.as_uri())
    run(session, repo, job, None)
    escaped = session.scalars(select(File).where(File.path == "escape.py")).one()
    assert escaped.content == "/etc/passwd"


def test_works_without_an_api_key(session: Session, source: Path) -> None:
    repo, job = make_job(session, source.as_uri())
    run(session, repo, job, None)
    assert (repo.status, repo.embedding_model) == ("ready", None)
    assert session.scalars(select(Chunk)).all()


def test_reindex_replaces_files_and_embeds_only_what_changed(
    session: Session, source: Path
) -> None:
    repo, job = make_job(session, source.as_uri())
    run(session, repo, job, FakeEmbedder())
    (source / "README.md").unlink()
    (source / "new.py").write_text("def added():\n    pass\n")
    head = commit(source)

    embedder = FakeEmbedder()
    _, second = make_job(session, repo.url, repo)
    run(session, repo, second, embedder)
    assert repo.last_commit_sha == head
    assert set(session.scalars(select(File.path))) == {"auth.py", "escape.py", "new.py"}
    assert len(embedder.texts) == 1
    assert "added" in embedder.texts[0]


def test_failed_reindex_keeps_the_old_index(session: Session, source: Path) -> None:
    repo, job = make_job(session, source.as_uri())
    run(session, repo, job, FakeEmbedder())
    old_sha = repo.last_commit_sha
    (source / "new.py").write_text("def added():\n    pass\n")
    commit(source)

    _, second = make_job(session, repo.url, repo)
    run(session, repo, second, FakeEmbedder(fail_on="added"))
    assert (second.status, second.error) == ("failed", "quota is used up")
    assert (repo.status, repo.last_commit_sha) == ("ready", old_sha)
    assert session.scalar(select(func.count()).select_from(File)) == 3


def test_repo_without_source_files_fails_with_a_message(session: Session, tmp_path: Path) -> None:
    path = tmp_path / "empty"
    path.mkdir()
    (path / "data.bin").write_bytes(b"\0")
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    commit(path)
    repo, job = make_job(session, path.as_uri())
    run(session, repo, job, None)
    assert (job.status, repo.status) == ("failed", "failed")
    assert "No supported source files" in (job.error or "")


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
    assert not (cloned.path / "escape.py").is_symlink()


def test_only_https_is_allowed_by_default(source: Path, tmp_path: Path) -> None:
    with pytest.raises(CloneError):
        clone_repo(source.as_uri(), tmp_path / "out", timeout=30)
