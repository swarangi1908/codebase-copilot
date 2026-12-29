"""Search and answers over a small indexed repo, with a scripted model instead of Gemini."""

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from copilot_api.main import app
from copilot_core.config import get_settings
from copilot_core.embeddings import EMBEDDING_DIMENSIONS, EmbeddingError
from copilot_core.files import SourceFile
from copilot_core.llm import LLMError, Reply
from copilot_core.models import IndexJob, Message, QueryTrace, Repo, RepoStatus
from copilot_core.providers import chat_llm, query_embedder
from copilot_core.search import reciprocal_rank_fusion
from copilot_core.tools import TOOL_DECLARATIONS, RepoTools
from copilot_worker.store import index_file, replace_index
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

FILES = {
    "src/auth.py": (
        "SECRET = 'x'\n"
        "\n\n"
        "def validate_token(token):\n"
        '    """Check that a login token is genuine."""\n'
        "    return token == SECRET\n"
    ),
    "src/app.py": (
        "from src.auth import validate_token\n"
        "\n\n"
        "class Server:\n"
        "    def handle(self, request):\n"
        "        def inner():\n"
        "            return validate_token(request)\n"
        "        return inner()\n"
        "\n\n"
        "def other(x):\n"
        "    return x.validate_token()\n"
    ),
    "docs/guide.md": "# Cooking\n\nBoil the pasta.\n",
}


def vector(text: str) -> list[float]:
    """Two topics are enough to tell whether vectors decide the order."""
    angle = [1.0, 0.0] if "pasta" in text or "dinner" in text else [0.0, 1.0]
    return angle + [0.0] * (EMBEDDING_DIMENSIONS - 2)


class FakeEmbedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        return [vector(text) for text in texts]


class BrokenEmbedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        raise EmbeddingError("rate limited")


class FakeLLM:
    """Plays back turns: text, a list of tool calls, both as a tuple, or an error."""

    def __init__(self, *turns: Any) -> None:
        self.turns = list(turns)
        self.requests: list[tuple[list[dict[str, Any]], bool]] = []

    def stream(
        self, system: str, contents: list[Any], tools: list[Any], *, allow_tools: bool
    ) -> Iterator[str | Reply]:
        self.requests.append((list(contents), allow_tools))
        turn = self.turns.pop(0) if len(self.turns) > 1 else self.turns[0]
        if isinstance(turn, Exception):
            raise turn
        text, calls = turn if isinstance(turn, tuple) else (turn, []) if isinstance(
            turn, str
        ) else ("", turn)  # fmt: skip
        yield from text  # one letter at a time
        parts = [{"text": text}] if text else []
        parts += [
            {"functionCall": {"name": name, "args": args, "id": f"id-{i}"}}
            for i, (name, args) in enumerate(calls)
        ]
        yield Reply("gemini-3.5-flash-lite", parts, prompt_tokens=100, completion_tokens=10)


def add_repo(session: Session, name: str, files: dict[str, str]) -> Repo:
    repo = Repo(
        url=f"https://github.com/{name}",
        name=name,
        status=RepoStatus.READY,
        embedding_model="test-model",
    )
    session.add(repo)
    session.flush()
    languages = {"py": "python", "md": "markdown"}
    indexed = [
        index_file(SourceFile(path, languages[path[-2:]], content), "symbol")
        for path, content in files.items()
    ]
    vectors = [vector(text) for file in indexed for text in file.embedding_texts()]
    replace_index(session, repo.id, indexed, vectors)
    session.commit()
    return repo


@pytest.fixture
def repo(session: Session) -> Repo:
    # A second repo with the same names: nothing of it may ever show up.
    add_repo(session, "other/repo", {"secret.py": "def validate_token(): pass\n"})
    return add_repo(session, "demo/repo", FILES)


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    app.dependency_overrides[query_embedder] = FakeEmbedder
    yield TestClient(app)
    app.dependency_overrides.clear()


def ask(
    client: TestClient,
    repo: Repo,
    llm: FakeLLM,
    question: str = "How are tokens checked?",
    **body: Any,
) -> list[tuple[str, dict[str, Any]]]:
    app.dependency_overrides[chat_llm] = lambda: llm
    response = client.post(f"/api/repos/{repo.id}/ask", json={"question": question, **body})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for block in response.text.strip().split("\n\n"):
        name, data = block.split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


# --- Search ---


def test_rrf_rewards_agreement() -> None:
    a, b, c = (uuid.uuid4() for _ in range(3))
    merged = reciprocal_rank_fusion([[a, b], [c, b]])
    assert merged[0] == (b, pytest.approx(2 / 62))


@pytest.mark.parametrize(
    ("mode", "query", "first"),
    [
        ("vector", "dinner ideas", "docs/guide.md"),
        ("keyword", "genuine login", "src/auth.py"),
        ("keyword", "validateToken", "src/auth.py"),
        ("symbol", "what does validate_token do?", "src/auth.py"),
        ("symbol", "inner", "src/app.py"),  # nested, so it has no chunk of its own
        ("hybrid", "validate_token", "src/auth.py"),
    ],
)
def test_search_modes(client: TestClient, repo: Repo, mode: str, query: str, first: str) -> None:
    hits = client.get(f"/api/repos/{repo.id}/search", params={"q": query, "mode": mode}).json()
    assert hits[0]["path"] == first
    assert "secret.py" not in {hit["path"] for hit in hits}


def test_search_survives_odd_input_and_missing_vectors(client: TestClient, repo: Repo) -> None:
    url = f"/api/repos/{repo.id}/search"
    for query in ("a & | ! ( :* '", "???", "\u65e5\u672c\u8a9e"):
        assert client.get(url, params={"q": query}).status_code == 200
    app.dependency_overrides[query_embedder] = BrokenEmbedder
    assert client.get(url, params={"q": "validate_token"}).json()
    assert client.get(url, params={"q": "x", "mode": "vector"}).status_code == 503


# --- Tools ---


def test_tools(session: Session, repo: Repo) -> None:
    tools = RepoTools(session, repo, FakeEmbedder())
    assert tools.run("list_dir", {}) == "docs/\nsrc/"
    assert tools.run("list_dir", {"path": "/src/"}) == "app.py\nauth.py"
    assert not tools.seen

    assert "src/auth.py:4-6\n4| def validate_token" in tools.run(
        "get_symbol", {"name": "validate_token()"}
    )
    assert tools.seen == {"src/auth.py": {4, 5, 6}}
    assert "handle(self" in tools.run("get_symbol", {"name": "Server.handle"})
    assert "Similar names: validate_token" in tools.run("get_symbol", {"name": "Validate"})

    assert tools.run("read_file", {"path": "src/app.py", "start": 4, "end": 5}) == (
        "src/app.py:4-5\n4| class Server:\n5|     def handle(self, request):\n(13 lines in total)"
    )

    callers = tools.run("find_callers", {"name": "validate_token"})
    assert "inner calls it\nsrc/app.py:7-7" in callers
    assert "module level imports it\nsrc/app.py:1-1" in callers
    assert "other calls it (possible: same name, target not resolved)" in callers
    assert "secret.py" not in callers
    assert "validate_token" in tools.run("search_code", {"query": "login"})


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("drop_table", {}),
        ("read_file", {}),
        ("read_file", {"path": "../../etc/passwd"}),
        ("read_file", {"path": "secret.py"}),
        ("read_file", {"path": "src/app.py", "start": 900}),
        ("read_file", {"path": "src/app.py", "start": "first"}),
        ("search_code", {"query": "x", "unknown": 1}),
        ("list_dir", {"path": "nope"}),
    ],
)
def test_tool_mistakes_become_messages(
    session: Session, repo: Repo, name: str, arguments: dict[str, Any]
) -> None:
    assert RepoTools(session, repo, None).run(name, arguments).startswith("Error: ")


def test_every_declared_tool_exists(session: Session, repo: Repo) -> None:
    tools = RepoTools(session, repo, None)
    for declared in TOOL_DECLARATIONS:
        assert "there is no tool" not in tools.run(declared["name"], {})


# --- Answers ---


def test_answer_uses_tools_and_checks_citations(
    client: TestClient, session: Session, repo: Repo
) -> None:
    llm = FakeLLM(
        ("Let me look.", [("find_callers", {"name": "validate_token"}), ("list_dir", {})]),
        "It compares it to a secret [src/auth.py:4-6]. It never expires [src/fake.py:1-9].",
    )
    events = ask(client, repo, llm)
    assert [name for name, _ in events if name != "token"] == [
        "start", "reset", "tool", "tool", "done",
    ]  # fmt: skip
    done = events[-1][1]
    assert done == {
        "text": "It compares it to a secret [src/auth.py:4-6]. It never expires.",
        "citations": [{"path": "src/auth.py", "start_line": 4, "end_line": 6}],
        "removed_citations": 1,
    }
    last_reset = max(i for i, (name, _) in enumerate(events) if name == "reset")
    assert "".join(d["text"] for n, d in events[last_reset:] if n == "token") == done["text"]

    # The search results came first, and each tool call got its own answer back.
    first, second = llm.requests[0][0], llm.requests[1][0]
    assert "def validate_token" in first[-1]["parts"][0]["text"]
    assert [part["functionResponse"]["id"] for part in second[-1]["parts"]] == ["id-0", "id-1"]

    question, answer = session.scalars(select(Message).order_by(Message.created_at)).all()
    assert (question.role, answer.role, answer.content) == ("user", "assistant", done["text"])
    assert answer.citations == done["citations"]
    trace = session.scalars(select(QueryTrace)).one()
    assert trace.message_id == question.id
    assert [call["name"] for call in trace.tool_calls] == ["find_callers", "list_dir"]
    assert (trace.prompt_tokens, trace.completion_tokens, trace.error) == (200, 20, None)
    assert trace.cost_usd == pytest.approx(200 * 0.3e-6 + 20 * 2.5e-6)


def test_the_last_step_must_answer(client: TestClient, repo: Repo) -> None:
    llm = FakeLLM([("list_dir", {})])  # would call tools forever
    events = ask(client, repo, llm)
    assert [allowed for _, allowed in llm.requests] == [True] * 5 + [False]
    assert events[-1][0] == "error"


def test_uncited_answers_carry_a_warning(client: TestClient, repo: Repo) -> None:
    assert "could be matched" in ask(client, repo, FakeLLM("Trust me."))[-1][1]["text"]
    honest = "I could not find this in the indexed code."
    assert ask(client, repo, FakeLLM(honest))[-1][1]["text"] == honest


def test_follow_up_questions_see_the_conversation(client: TestClient, repo: Repo) -> None:
    llm = FakeLLM("First [src/auth.py:4-6].", "Second [src/auth.py:4-6].")
    conversation = ask(client, repo, llm, "One?")[0][1]["conversation_id"]
    again = ask(client, repo, llm, "Two?", conversation_id=conversation)
    assert again[0][1]["conversation_id"] == conversation
    contents = llm.requests[1][0]
    assert [content["role"] for content in contents] == ["user", "model", "user"]
    assert contents[0]["parts"][0]["text"] == "One?"


def test_model_failures_are_reported_and_recorded(
    client: TestClient, session: Session, repo: Repo
) -> None:
    assert ask(client, repo, FakeLLM(LLMError("Gemini is busy")))[-1] == (
        "error",
        {"message": "Gemini is busy"},
    )
    # Details of unexpected errors stay in the log.
    assert "boom" not in json.dumps(ask(client, repo, FakeLLM(RuntimeError("boom")))[-1])
    errors = session.scalars(select(QueryTrace.error).order_by(QueryTrace.created_at)).all()
    assert errors == ["LLMError: Gemini is busy", "RuntimeError: boom"]


def test_requests_that_cannot_be_answered(client: TestClient, session: Session, repo: Repo) -> None:
    def status(repo_id: uuid.UUID, **body: Any) -> int:
        return client.post(f"/api/repos/{repo_id}/ask", json={"question": "x", **body}).status_code

    app.dependency_overrides[chat_llm] = lambda: None
    assert status(repo.id) == 503
    app.dependency_overrides[chat_llm] = lambda: FakeLLM("x")
    assert status(uuid.uuid4()) == 404
    assert status(repo.id, question="") == 422
    assert status(repo.id, conversation_id=str(uuid.uuid4())) == 404
    unindexed = Repo(url="https://github.com/new/repo", name="new/repo")
    session.add(unindexed)
    session.commit()
    assert status(unindexed.id) == 409


# --- Code viewer and symbol search ---


def test_files(client: TestClient, repo: Repo) -> None:
    url = f"/api/repos/{repo.id}/files"
    body = client.get(url, params={"path": "src/app.py", "start": 4, "end": 5}).json()
    assert body == {
        "path": "src/app.py",
        "language": "python",
        "start_line": 4,
        "total_lines": 13,
        "content": "class Server:\n    def handle(self, request):",
    }
    assert client.get(url, params={"path": "src/app.py"}).json()["content"] == FILES["src/app.py"]
    assert client.get(url, params={"path": "secret.py"}).status_code == 404


def test_symbols(client: TestClient, repo: Repo) -> None:
    url = f"/api/repos/{repo.id}/symbols"
    [found] = client.get(url, params={"name": "HAND"}).json()
    assert (found["name"], found["parent"], found["path"]) == ("handle", "Server", "src/app.py")
    names = [symbol["name"] for symbol in client.get(url, params={"name": "er"}).json()]
    assert names == ["inner", "other", "Server"]
    assert client.get(url, params={"name": "%"}).json() == []


def test_list_repos_shows_the_newest_job(client: TestClient, session: Session, repo: Repo) -> None:
    for status in ("failed", "done"):
        session.add(IndexJob(repo_id=repo.id, status=status))
        session.commit()
    listed = client.get("/api/repos").json()
    assert [item["repo"]["name"] for item in listed] == ["demo/repo", "other/repo"]
    assert listed[0]["latest_job"]["status"] == "done"
    assert listed[1]["latest_job"] is None


# --- The public demo ---


@pytest.fixture
def demo(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DEMO", "true")
    monkeypatch.setenv("DEMO_QUESTIONS_PER_MINUTE", "2")
    monkeypatch.setenv("DEMO_QUESTIONS_PER_DAY", "1000000")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_demo_is_limited_and_reuses_answers(client: TestClient, repo: Repo, demo: None) -> None:
    assert client.get("/api/config").json()["demo"] is True
    assert client.post("/api/repos", json={"url": "https://github.com/a/b"}).status_code == 403
    assert client.post(f"/api/repos/{repo.id}/reindex").status_code == 403

    client.headers["x-forwarded-for"] = str(uuid.uuid4())  # a new visitor every run
    llm = FakeLLM("A secret [src/auth.py:4-6].")
    first = ask(client, repo, llm, "How?")
    again = ask(client, repo, llm, "  how? ")
    assert len(llm.requests) == 1
    assert again[-1] == first[-1]

    conversation = again[0][1]["conversation_id"]
    ask(client, repo, llm, "And then?", conversation_id=conversation)
    assert len(llm.requests[-1][0]) == 3  # the cached exchange is part of the conversation

    response = client.post(f"/api/repos/{repo.id}/ask", json={"question": "One more?"})
    assert response.status_code == 429
    assert ask(client, repo, llm, "how?")[-1] == first[-1]  # cached answers are always free
