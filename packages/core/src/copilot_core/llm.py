"""Streaming client for Gemini, with tool calls and fallback between models."""

import json
import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from copilot_core.embeddings import DailyQuotaError, error_body, rate_limit_delay

logger = logging.getLogger(__name__)

_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
# US dollars per million input and output tokens on the paid tier, checked on 2026-12-22.
# The free tier costs nothing; this records what a question would cost at scale.
PRICES = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.8-flash": (1.50, 7.50),  # the price from 2027-01-01
    "gemini-3.6-flash": (1.50, 7.50),  # the price from 2027-01-01
}


class LLMError(Exception):
    """A failure with a message that is safe to show to the user."""


@dataclass
class Reply:
    """A finished model turn. `parts` must be sent back unchanged: they carry signatures."""

    model: str
    parts: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0  # includes thinking, which is billed as output

    @property
    def tool_calls(self) -> list[dict[str, Any]]:
        return [part["functionCall"] for part in self.parts if "functionCall" in part]

    @property
    def cost_usd(self) -> float | None:
        if self.model not in PRICES:
            return None
        price_in, price_out = PRICES[self.model]
        return (self.prompt_tokens * price_in + self.completion_tokens * price_out) / 1_000_000


class LLM(Protocol):
    def stream(
        self,
        system: str,
        contents: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        allow_tools: bool,
    ) -> Iterator[str | Reply]:
        """Yield text as it arrives, then the finished Reply."""
        ...


class _Unavailable(Exception):
    def __init__(self, delay: float) -> None:
        self.delay = delay


class GeminiLLM:
    def __init__(
        self,
        api_key: str,
        models: list[str],
        *,
        max_wait: float = 30,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key
        self._models = models
        self._max_wait = max_wait
        self._client = client or httpx.Client(timeout=httpx.Timeout(60, connect=10))
        self._sleep = sleep

    def stream(
        self,
        system: str,
        contents: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        allow_tools: bool,
    ) -> Iterator[str | Reply]:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "tools": [{"functionDeclarations": tools}],
            "toolConfig": {"functionCallingConfig": {"mode": "AUTO" if allow_tools else "NONE"}},
            "generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}},
        }
        waited = 0.0
        while True:
            delays = []
            for model in list(self._models):
                try:
                    yield from self._try(model, body)
                    return
                except DailyQuotaError:
                    logger.warning("Daily quota for %s is used up", model)
                    self._models = [other for other in self._models if other != model]
                except _Unavailable as exc:
                    delays.append(exc.delay)
            if not delays:
                raise LLMError("Today's free Gemini quota is used up. Try again tomorrow.")
            delay = min(delays)
            if waited + delay > self._max_wait:
                raise LLMError("Gemini is busy or rate limited. Try again in a minute.")
            logger.info("All models are busy; retrying in %.0f seconds", delay)
            self._sleep(delay)
            waited += delay

    def _try(self, model: str, body: dict[str, Any]) -> Iterator[str | Reply]:
        reply = Reply(model)
        started = False
        try:
            with self._client.stream(
                "POST",
                f"{_BASE}/{model}:streamGenerateContent",
                params={"alt": "sse"},
                json=body,
                headers={"x-goog-api-key": self._api_key},
            ) as response:
                if not response.is_success:
                    response.read()
                    self._raise(model, response)
                for line in response.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    for text in _read_event(json.loads(line[6:]), reply):
                        started = True
                        yield text
        except httpx.TransportError as exc:
            # Once text is on screen, starting over would show it twice.
            if started:
                raise LLMError("The connection to Gemini was lost. Try again.") from exc
            raise _Unavailable(2.0) from exc
        yield reply

    def _raise(self, model: str, response: httpx.Response) -> None:
        status = response.status_code
        logger.warning("%s returned %d", model, status)
        if status == 429:
            raise _Unavailable(rate_limit_delay(response) or 10.0)
        if status >= 500:
            raise _Unavailable(3.0)
        message = str(error_body(response).get("message", ""))
        if status in (401, 403) or "API key" in message:
            raise LLMError("Gemini rejected the API key. Check GEMINI_API_KEY.")
        logger.error("Gemini error: %s", message[:1000])
        raise LLMError(f"Gemini rejected the request (HTTP {status})")


def _read_event(event: dict[str, Any], reply: Reply) -> Iterator[str]:
    usage = event.get("usageMetadata", {})
    if usage:
        reply.prompt_tokens = usage.get("promptTokenCount", 0)
        reply.completion_tokens = usage.get("candidatesTokenCount", 0) + usage.get(
            "thoughtsTokenCount", 0
        )
    for candidate in event.get("candidates", [])[:1]:
        for part in candidate.get("content", {}).get("parts", []):
            reply.parts.append(part)
            if part.get("text") and not part.get("thought"):
                yield part["text"]
