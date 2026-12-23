"""Hybrid retrieval: meaning, keywords and exact symbol names, merged into one ranking."""

import logging
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import Select, func, select, text
from sqlalchemy.orm import Session

from copilot_core.chunking import keyword_text
from copilot_core.embeddings import Embedder, EmbeddingError, query_text
from copilot_core.models import Chunk, File, Repo, Symbol

logger = logging.getLogger(__name__)

CANDIDATES = 50  # how deep each search goes before merging
RRF_K = 60  # the usual constant: how quickly a lower rank stops mattering


class SearchMode(StrEnum):
    HYBRID = "hybrid"
    VECTOR = "vector"
    KEYWORD = "keyword"
    SYMBOL = "symbol"


@dataclass(frozen=True)
class SearchResult:
    chunk_id: uuid.UUID
    path: str
    start_line: int
    end_line: int
    symbol: str | None
    content: str
    score: float


def search(
    session: Session,
    repo: Repo,
    query: str,
    *,
    embedder: Embedder | None,
    mode: SearchMode = SearchMode.HYBRID,
    limit: int = 10,
) -> list[SearchResult]:
    rankings: list[list[uuid.UUID]] = []
    if mode in (SearchMode.HYBRID, SearchMode.VECTOR):
        try:
            rankings.append(_by_meaning(session, repo, query, embedder))
        except EmbeddingError as exc:
            if mode == SearchMode.VECTOR:
                raise
            # Two of the three searches still work, which beats failing the question.
            logger.warning("Searching without vectors: %s", exc)
    if mode in (SearchMode.HYBRID, SearchMode.KEYWORD):
        rankings.append(_by_keyword(session, repo, query))
    if mode in (SearchMode.HYBRID, SearchMode.SYMBOL):
        rankings.append(_by_symbol(session, repo, query))
    return _load(session, reciprocal_rank_fusion(rankings)[:limit])


def reciprocal_rank_fusion(rankings: list[list[uuid.UUID]]) -> list[tuple[uuid.UUID, float]]:
    """Merge ranked lists: each one adds 1 / (k + rank), so agreement between them wins."""
    scores: dict[uuid.UUID, float] = defaultdict(float)
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += 1 / (RRF_K + rank)
    return sorted(scores.items(), key=lambda item: -item[1])


def _chunks_in(repo: Repo) -> Select[uuid.UUID]:
    return select(Chunk.id).join(File, Chunk.file_id == File.id).where(File.repo_id == repo.id)


def _by_meaning(
    session: Session, repo: Repo, query: str, embedder: Embedder | None
) -> list[uuid.UUID]:
    if repo.embedding_model is None:
        raise EmbeddingError("This repo was indexed without embeddings")
    if embedder is None:
        raise EmbeddingError("GEMINI_API_KEY is not set")
    [vector] = embedder.embed([query_text(query)])
    # Keep scanning the index until enough chunks from this repo turn up, not just any repo's.
    session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    distance = Chunk.embedding.cosine_distance(vector)
    return list(session.scalars(_chunks_in(repo).order_by(distance).limit(CANDIDATES)))


def _by_keyword(session: Session, repo: Repo, query: str) -> list[uuid.UUID]:
    # keyword_text leaves only letters and digits, so this cannot break the tsquery syntax.
    words = dict.fromkeys(keyword_text(query).split())
    if not words:
        return []
    tsquery = func.to_tsquery("english", " | ".join(words))
    rank = func.ts_rank_cd(Chunk.tsv, tsquery, 1)  # 1: temper the advantage of long chunks
    statement = _chunks_in(repo).where(Chunk.tsv.op("@@")(tsquery))
    return list(session.scalars(statement.order_by(rank.desc(), Chunk.id).limit(CANDIDATES)))


def _by_symbol(session: Session, repo: Repo, query: str) -> list[uuid.UUID]:
    words = dict.fromkeys(re.findall(r"[\w$]{2,}", query))
    if not words:
        return []
    statement = (
        _chunks_in(repo)
        .join(Symbol, Symbol.file_id == File.id)
        # By line rather than symbol_id, so nested functions are found inside their parent's chunk.
        .where(
            Symbol.name.in_(words),
            Chunk.start_line <= Symbol.start_line,
            Chunk.end_line >= Symbol.start_line,
        )
        # Longer names are rarer, so a match on one says more.
        .order_by(func.length(Symbol.name).desc(), File.path, Symbol.start_line)
        .limit(CANDIDATES)
    )
    return list(dict.fromkeys(session.scalars(statement)))


def _load(session: Session, ranked: list[tuple[uuid.UUID, float]]) -> list[SearchResult]:
    rows = {
        chunk.id: (chunk, path, symbol)
        for chunk, path, symbol in session.execute(
            select(Chunk, File.path, Symbol.name)
            .join(File, Chunk.file_id == File.id)
            .outerjoin(Symbol, Chunk.symbol_id == Symbol.id)
            .where(Chunk.id.in_([chunk_id for chunk_id, _ in ranked]))
        )
    }
    results = []
    for chunk_id, score in ranked:
        chunk, path, symbol = rows[chunk_id]
        results.append(
            SearchResult(
                chunk_id, path, chunk.start_line, chunk.end_line, symbol, chunk.content, score
            )
        )
    return results
