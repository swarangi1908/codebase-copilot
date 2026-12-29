"""Keeps a public deployment inside its free quotas: rate limits and cached answers.

Everything here lives in Redis, does nothing unless DEMO is set, and survives a Redis outage.
"""

import hashlib
import json
import logging
import time

import redis
from copilot_core.agent import Answer
from copilot_core.citations import Citation
from copilot_core.config import get_settings
from copilot_core.models import Repo
from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)

CACHE_SECONDS = 7 * 24 * 3600


def _redis() -> redis.Redis:
    return redis.Redis.from_url(
        get_settings().redis_url, socket_connect_timeout=2, socket_timeout=2
    )


def check_limits(request: Request, action: str, per_minute: int, per_day: int) -> None:
    """Limit each visitor per minute, and everyone together per day."""
    if not get_settings().demo:
        return
    # Hashed, so no addresses are stored. A visitor can fake this header; the daily cap cannot
    # be avoided that way.
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    address = forwarded or (request.client.host if request.client else "")
    visitor = hashlib.sha256(address.encode()).hexdigest()[:16]
    now = int(time.time())
    minute_key = f"limit:{action}:{visitor}:{now // 60}"
    day_key = f"limit:{action}:day:{now // 86400}"
    try:
        with _redis() as client, client.pipeline() as pipe:
            pipe.incr(minute_key).expire(minute_key, 120)
            pipe.incr(day_key).expire(day_key, 2 * 86400)
            in_minute, _, in_day, _ = pipe.execute()
    except redis.RedisError:
        logger.warning("Could not check the rate limit")
        return
    if in_minute > per_minute:
        raise HTTPException(429, "Too many requests. Wait a minute and try again.")
    if in_day > per_day:
        raise HTTPException(429, "The demo has reached its limit for today. Try again tomorrow.")


def _cache_key(repo: Repo, question: str) -> str:
    parts = [
        str(repo.id),
        repo.last_commit_sha or "",
        get_settings().llm_models,
        " ".join(question.lower().split()),
    ]
    return "answer:" + hashlib.sha256("\n".join(parts).encode()).hexdigest()


def cached_answer(repo: Repo, question: str) -> Answer | None:
    if not get_settings().demo:
        return None
    try:
        with _redis() as client:
            raw = client.get(_cache_key(repo, question))
    except redis.RedisError:
        return None
    if not isinstance(raw, bytes):
        return None
    saved = json.loads(raw)
    citations = [Citation(*citation) for citation in saved["citations"]]
    return Answer(saved["text"], citations, saved["removed"])


def cache_answer(repo: Repo, question: str, answer: Answer) -> None:
    if not get_settings().demo or not answer.citations:
        return  # an answer without citations is not worth repeating
    citations = [[c.path, c.start_line, c.end_line] for c in answer.citations]
    saved = {"text": answer.text, "citations": citations, "removed": answer.removed_citations}
    try:
        with _redis() as client:
            client.set(_cache_key(repo, question), json.dumps(saved), ex=CACHE_SECONDS)
    except redis.RedisError:
        logger.warning("Could not cache an answer")
