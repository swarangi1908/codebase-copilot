import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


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


class SearchHit(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    path: str
    start_line: int
    end_line: int
    symbol: str | None
    content: str
    score: float


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = None  # leave out to start a new conversation


class ConfigOut(BaseModel):
    demo: bool  # repos cannot be added
    can_ask: bool


class FileOut(BaseModel):
    path: str
    language: str
    start_line: int
    total_lines: int
    content: str


class SymbolOut(BaseModel):
    name: str
    kind: str
    parent: str | None
    signature: str
    path: str
    start_line: int
    end_line: int
