"""Calls the server through a real MCP client, in memory."""

import asyncio
from typing import Any

import pytest
from copilot_core.files import SourceFile
from copilot_core.llm import Reply
from copilot_core.models import QueryTrace, Repo
from copilot_mcp import server as mcp_server
from copilot_worker.store import index_file, replace_index
from mcp import Client
from sqlalchemy import select
from sqlalchemy.orm import Session

SOURCE = "def greet():\n    return 'hi'\n\n\ndef main():\n    greet()\n"


@pytest.fixture(autouse=True)
def repos(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_server, "get_embedder", lambda: None)
    for name in ("Demo/App", "other/tool", "demo/empty"):
        repo = Repo(url=f"https://github.com/{name.lower()}", name=name, last_commit_sha="abc123")
        session.add(repo)
        session.flush()
        if name != "demo/empty":
            files = [index_file(SourceFile("app.py", "python", SOURCE), "symbol")]
            replace_index(session, repo.id, files, None)
    session.commit()


def call(tool: str, **arguments: Any) -> str:
    async def run() -> str:
        async with Client(mcp_server.server) as client:
            result = await client.call_tool(tool, arguments)
            assert not result.is_error, result
            return result.content[0].text  # type: ignore[union-attr]

    return asyncio.run(run())


def test_every_tool_is_described_and_read_only() -> None:
    async def listed() -> Any:
        async with Client(mcp_server.server) as client:
            return (await client.list_tools()).tools

    tools = asyncio.run(listed())
    assert {tool.name for tool in tools} == {
        "list_repos", "search_code", "get_symbol", "read_file", "find_callers", "list_dir",
        "ask_repo",
    }  # fmt: skip
    for tool in tools:
        assert tool.description
        assert tool.annotations.read_only_hint
        for name, field in tool.input_schema.get("properties", {}).items():
            assert field.get("description"), f"{tool.name}.{name}"


def test_tools() -> None:
    assert call("list_repos") == "Demo/App (commit abc123)\nother/tool (commit abc123)"
    assert "app.py:1-2" in call("get_symbol", repo="demo/app", name="greet")
    assert "app.py:1-2" in call("search_code", repo="app", query="greet", k=3)
    assert "main calls it\napp.py:6-6" in call("find_callers", repo="tool", symbol="greet")
    assert "(7 lines in total)" in call("read_file", repo="tool", path="app.py", end=2)
    assert call("list_dir", repo="tool") == "app.py"


def test_unknown_repos_are_explained() -> None:
    assert "Indexed repos: Demo/App, other/tool" in call("list_dir", repo="empty")


def test_ask_repo(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_server, "get_llm", lambda: None)
    assert "GEMINI_API_KEY" in call("ask_repo", repo="app", question="greet?")

    class FakeLLM:
        def stream(self, *_: Any, **__: Any) -> Any:
            yield "It says hi [app.py:1-2]."
            yield Reply("fake")

    monkeypatch.setattr(mcp_server, "get_llm", FakeLLM)
    answer = call("ask_repo", repo="app", question="What does greet do?")
    assert answer == "It says hi [app.py:1-2]."
    trace = session.scalars(select(QueryTrace)).one()
    assert (trace.model, trace.error) == ("fake", None)
