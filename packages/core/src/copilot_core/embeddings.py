"""Client for the Gemini embedding API."""

import logging
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "gemini-embedding-2"
EMBEDDING_DIMENSIONS = 768  # changing this needs a migration and a full re-index
MAX_TEXT_CHARS = 12_000
MAX_ATTEMPTS = 8
_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{EMBEDDING_MODEL}"


class EmbeddingError(Exception):
    """An embedding failure with a message that is safe to show to the user."""


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


def document_text(title: str, content: str) -> str:
    """The format Google documents for the things being searched."""
    return f"title: {title} | text: {content}"[:MAX_TEXT_CHARS]


class GeminiEmbedder:
    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key
        self._client = client or httpx.Client(timeout=60)
        self._sleep = sleep

    def embed(self, texts: list[str]) -> list[list[float]]:
        """One vector per text, in order. Waits out per-minute rate limits."""
        body = {
            "requests": [
                {
                    "model": f"models/{EMBEDDING_MODEL}",
                    "content": {"parts": [{"text": text}]},
                    "outputDimensionality": EMBEDDING_DIMENSIONS,
                }
                for text in texts
            ]
        }
        vectors = [item["values"] for item in self._post(body)["embeddings"]]
        if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
            raise EmbeddingError("Gemini returned an unexpected number of embeddings")
        return vectors

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(MAX_ATTEMPTS):
            delay = min(2.0**attempt, 60.0)
            try:
                # The key goes in a header, because URLs end up in logs.
                response = self._client.post(
                    f"{_URL}:batchEmbedContents",
                    json=body,
                    headers={"x-goog-api-key": self._api_key},
                )
            except httpx.TransportError as exc:
                logger.warning("Gemini request failed: %s", type(exc).__name__)
            else:
                if response.is_success:
                    result: dict[str, Any] = response.json()
                    return result
                if response.status_code == 429:
                    delay = _rate_limit_delay(response) or max(delay, 5.0)
                elif response.status_code < 500:
                    raise EmbeddingError(_explain(response))
                logger.warning("Gemini returned %d", response.status_code)
            if attempt + 1 < MAX_ATTEMPTS:
                logger.info("Retrying in %.0f seconds", delay)
                self._sleep(delay)
        raise EmbeddingError("Gemini is unavailable or rate limited. Try again later.")


def _error(response: httpx.Response) -> dict[str, Any]:
    try:
        error = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        return {}
    return error if isinstance(error, dict) else {}


def _rate_limit_delay(response: httpx.Response) -> float | None:
    """How long Gemini asks us to wait. Raises if the daily quota is gone, as waiting is no use."""
    delay = None
    for detail in _error(response).get("details", []):
        for violation in detail.get("violations", []):
            if "PerDay" in violation.get("quotaId", ""):
                raise EmbeddingError(
                    "Today's free Gemini quota is used up. Try again tomorrow; "
                    "finished work is kept."
                )
        if "retryDelay" in detail:
            delay = min(float(detail["retryDelay"].removesuffix("s")) + 1, 120.0)
    return delay


def _explain(response: httpx.Response) -> str:
    if response.status_code in (401, 403) or "API key" in _error(response).get("message", ""):
        return "Gemini rejected the API key. Check GEMINI_API_KEY."
    logger.error("Gemini error: %s", response.text[:1000])
    return f"Gemini rejected the request (HTTP {response.status_code})"
