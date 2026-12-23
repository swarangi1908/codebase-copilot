import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from copilot_core.llm import GeminiLLM, LLMError, Reply


def sse(*events: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\r\n\r\n" for e in events))


def event(*parts: dict[str, Any], **usage: int) -> dict[str, Any]:
    return {"candidates": [{"content": {"parts": list(parts)}}], "usageMetadata": usage}


def run(
    handler: Callable[[httpx.Request], httpx.Response], slept: list[float] | None = None
) -> list[str | Reply]:
    llm = GeminiLLM(
        "secret",
        ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=(slept if slept is not None else []).append,
    )
    return list(llm.stream("system", [], [], allow_tools=True))


def test_streams_text_and_keeps_every_part() -> None:
    call = {"functionCall": {"name": "x", "id": "1"}, "thoughtSignature": "abc"}

    def handler(request: httpx.Request) -> httpx.Response:
        assert "secret" not in str(request.url)
        return sse(
            event({"text": "thinking", "thought": True}, {"text": "Hel"}),
            event({"text": "lo"}, call, promptTokenCount=1_000_000, candidatesTokenCount=600_000,
                  thoughtsTokenCount=400_000),
        )  # fmt: skip

    *text, reply = run(handler)
    assert text == ["Hel", "lo"]
    assert isinstance(reply, Reply)
    assert reply.parts[-1] == call
    assert reply.tool_calls == [{"name": "x", "id": "1"}]
    assert (reply.completion_tokens, reply.cost_usd) == (1_000_000, 2.8)


def test_falls_back_to_the_next_model() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503) if "3.5" in str(request.url) else sse(event({"text": "ok"}))

    text, reply = run(handler)
    assert text == "ok"
    assert isinstance(reply, Reply)
    assert reply.model == "gemini-3.1-flash-lite"


def limited(detail: dict[str, Any]) -> httpx.Response:
    return httpx.Response(429, json={"error": {"details": [detail]}})


def test_waits_a_little_then_gives_up() -> None:
    slept: list[float] = []
    with pytest.raises(LLMError, match="in a minute"):
        run(lambda _: limited({"retryDelay": "11s"}), slept)
    assert slept == [12.0, 12.0]


def test_daily_quota_and_bad_keys_fail_at_once() -> None:
    slept: list[float] = []
    with pytest.raises(LLMError, match="tomorrow"):
        run(lambda _: limited({"violations": [{"quotaId": "RequestsPerDay"}]}), slept)
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        run(lambda _: httpx.Response(403, json={}), slept)
    assert slept == []
