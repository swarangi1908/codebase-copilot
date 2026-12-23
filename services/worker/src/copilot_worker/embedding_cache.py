import hashlib
import logging
import struct
from collections.abc import Iterator
from typing import cast

import redis
from copilot_core.embeddings import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL, Embedder

logger = logging.getLogger(__name__)

BATCH_SIZE = 50
BATCH_CHARS = 40_000
TTL_SECONDS = 30 * 24 * 3600
_VECTOR = struct.Struct(f"<{EMBEDDING_DIMENSIONS}f")


class EmbeddingCache:
    """Keeps vectors in Redis, so a retried or repeated index does not spend quota twice."""

    def __init__(self, embedder: Embedder, client: redis.Redis) -> None:
        self._embedder = embedder
        self._client = client

    def embed(self, texts: list[str]) -> Iterator[list[list[float]]]:
        """Yield vectors for the texts, in order, one batch at a time."""
        for batch in _batches(texts):
            keys = [_key(text) for text in batch]
            cached = cast(list[bytes | None], self._client.mget(keys))
            vectors = [list(_VECTOR.unpack(raw)) if raw else None for raw in cached]
            missing = [i for i, vector in enumerate(vectors) if vector is None]
            if missing:
                fresh = self._embedder.embed([batch[i] for i in missing])
                with self._client.pipeline(transaction=False) as pipe:
                    for i, vector in zip(missing, fresh, strict=True):
                        vectors[i] = vector
                        pipe.set(keys[i], _VECTOR.pack(*vector), ex=TTL_SECONDS)
                    pipe.execute()
            yield [vector for vector in vectors if vector is not None]


def _key(text: str) -> str:
    digest = hashlib.sha256(text.encode()).hexdigest()
    return f"embedding:{EMBEDDING_MODEL}:{EMBEDDING_DIMENSIONS}:{digest}"


def _batches(texts: list[str]) -> Iterator[list[str]]:
    batch: list[str] = []
    size = 0
    for text in texts:
        if batch and (len(batch) == BATCH_SIZE or size + len(text) > BATCH_CHARS):
            yield batch
            batch, size = [], 0
        batch.append(text)
        size += len(text)
    if batch:
        yield batch
