import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class RepoCreate(BaseModel):
    url: str


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    commit_sha: str | None
    files_total: int
    files_done: int
    error: str | None
    created_at: datetime


class RepoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    url: str
    name: str
    default_branch: str | None
    last_commit_sha: str | None
    status: str
    embedding_model: str | None
    created_at: datetime


class RepoWithJob(BaseModel):
    repo: RepoOut
    latest_job: JobOut | None
