import uuid
from collections.abc import Iterator

import pytest
from copilot_api.main import app, get_enqueue
from copilot_core.models import IndexJob, JobStatus, Repo, RepoStatus
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

URL = "https://github.com/pallets/flask"


@pytest.fixture
def queued() -> list[uuid.UUID]:
    return []


@pytest.fixture
def client(session: Session, queued: list[uuid.UUID]) -> Iterator[TestClient]:
    app.dependency_overrides[get_enqueue] = lambda: queued.append
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "redis": "ok"}


def test_add_repo_queues_a_job(client: TestClient, queued: list[uuid.UUID]) -> None:
    response = client.post("/api/repos", json={"url": URL})
    assert response.status_code == 202
    body = response.json()
    assert body["repo"]["name"] == "pallets/flask"
    assert body["latest_job"]["status"] == "queued"
    assert [str(job_id) for job_id in queued] == [body["latest_job"]["id"]]
    assert client.get(f"/api/repos/{body['repo']['id']}").json() == body


def test_adding_the_same_repo_again_does_not_queue_twice(
    client: TestClient, queued: list[uuid.UUID]
) -> None:
    first = client.post("/api/repos", json={"url": URL})
    second = client.post("/api/repos", json={"url": f"{URL}.git"})
    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(queued) == 1


def test_a_failed_repo_can_be_retried(
    client: TestClient, session: Session, queued: list[uuid.UUID]
) -> None:
    client.post("/api/repos", json={"url": URL})
    session.get_one(IndexJob, queued[0]).status = JobStatus.FAILED
    session.commit()
    assert client.post("/api/repos", json={"url": URL}).status_code == 202
    assert len(queued) == 2


def test_queue_outage_is_reported_and_recorded(client: TestClient, session: Session) -> None:
    def broken(job_id: uuid.UUID) -> None:
        raise ConnectionError

    app.dependency_overrides[get_enqueue] = lambda: broken
    assert client.post("/api/repos", json={"url": URL}).status_code == 503
    assert session.scalars(select(IndexJob)).one().status == JobStatus.FAILED


def test_bad_url_creates_nothing(client: TestClient, session: Session) -> None:
    assert client.post("/api/repos", json={"url": "https://example.com/a/b"}).status_code == 422
    assert session.scalar(select(func.count()).select_from(IndexJob)) == 0


def test_unknown_repo_is_404(client: TestClient) -> None:
    assert client.get(f"/api/repos/{uuid.uuid4()}").status_code == 404


def finish(session: Session, job_id: uuid.UUID, repo_status: RepoStatus) -> None:
    job = session.get_one(IndexJob, job_id)
    job.status = JobStatus.DONE
    session.get_one(Repo, job.repo_id).status = repo_status
    session.commit()


def test_only_indexed_repos_are_left_alone(
    client: TestClient, session: Session, queued: list[uuid.UUID]
) -> None:
    client.post("/api/repos", json={"url": URL})
    finish(session, queued[0], RepoStatus.CLONED)  # a week 1 repo has no index yet
    assert client.post("/api/repos", json={"url": URL}).status_code == 202
    finish(session, queued[1], RepoStatus.READY)
    assert client.post("/api/repos", json={"url": URL}).status_code == 200
    assert len(queued) == 2


def test_latest_job_reports_progress(
    client: TestClient, session: Session, queued: list[uuid.UUID]
) -> None:
    repo_id = client.post("/api/repos", json={"url": URL}).json()["repo"]["id"]
    job = session.get_one(IndexJob, queued[0])
    job.files_done, job.files_total = 3, 10
    session.commit()
    body = client.get(f"/api/repos/{repo_id}/jobs/latest").json()
    assert (body["files_done"], body["files_total"]) == (3, 10)
    assert client.get(f"/api/repos/{uuid.uuid4()}/jobs/latest").status_code == 404


def test_reindex_queues_one_job_at_a_time(
    client: TestClient, session: Session, queued: list[uuid.UUID]
) -> None:
    repo_id = client.post("/api/repos", json={"url": URL}).json()["repo"]["id"]
    assert client.post(f"/api/repos/{repo_id}/reindex").status_code == 200
    finish(session, queued[0], RepoStatus.READY)
    assert client.post(f"/api/repos/{repo_id}/reindex").status_code == 202
    assert len(queued) == 2
    assert client.post(f"/api/repos/{uuid.uuid4()}/reindex").status_code == 404
