import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from copilot_core.embeddings import EMBEDDING_DIMENSIONS, EmbeddingError, GeminiEmbedder


def ok(request: httpx.Request) -> httpx.Response:
    count = len(json.loads(request.content)["requests"])
    values = [[float(i)] * EMBEDDING_DIMENSIONS for i in range(count)]
    return httpx.Response(200, json={"embeddings": [{"values": v} for v in values]})


def limited(detail: dict[str, Any]) -> httpx.Response:
    return httpx.Response(429, json={"error": {"message": "slow down", "details": [detail]}})


def embedder(
    handler: Callable[[httpx.Request], httpx.Response], slept: list[float]
) -> GeminiEmbedder:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return GeminiEmbedder("secret", client=client, sleep=slept.append)


def test_returns_one_vector_per_text_and_keeps_the_key_out_of_the_url() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "secret" not in str(request.url)
        assert request.headers["x-goog-api-key"] == "secret"
        return ok(request)

    assert [v[0] for v in embedder(handler, []).embed(["a", "b"])] == [0.0, 1.0]


def test_waits_as_long_as_gemini_asks() -> None:
    replies = [limited({"retryDelay": "20s"}), httpx.Response(503)]
    slept: list[float] = []
    embedder(lambda r: replies.pop(0) if replies else ok(r), slept).embed(["a"])
    assert slept == [21.0, 2.0]


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (limited({"violations": [{"quotaId": "EmbedRequestsPerDayPerProject"}]}), "tomorrow"),
        (httpx.Response(400, json={"error": {"message": "API key not valid"}}), "GEMINI_API_KEY"),
        (httpx.Response(400, json={"error": {"message": "bad"}}), "HTTP 400"),
    ],
)
def test_permanent_errors_are_not_retried(reply: httpx.Response, message: str) -> None:
    slept: list[float] = []
    with pytest.raises(EmbeddingError, match=message):
        embedder(lambda _: reply, slept).embed(["a"])
    assert slept == []
