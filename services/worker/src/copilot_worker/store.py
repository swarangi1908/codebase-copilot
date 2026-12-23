"""Builds a repo's index in memory, then writes it to PostgreSQL in one go."""

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

from copilot_core import graph, models
from copilot_core.chunking import Chunk, chunk_by_symbol, chunk_fixed, describe, keyword_text
from copilot_core.embeddings import document_text
from copilot_core.files import PARSED_LANGUAGES, SourceFile
from copilot_core.parsing import ParsedFile, parse
from sqlalchemy import bindparam, delete, func, insert
from sqlalchemy.orm import Session

MAX_KEYWORD_CHARS = 200_000  # PostgreSQL limits a tsvector to 1 MB
_PARSED = set(PARSED_LANGUAGES.values())


@dataclass
class IndexedFile:
    source: SourceFile
    parsed: ParsedFile
    chunks: list[Chunk]

    def header(self, chunk: Chunk) -> str:
        return describe(self.source.path, self.parsed.symbols, chunk.symbol)

    def embedding_texts(self) -> list[str]:
        return [document_text(self.header(chunk), chunk.content) for chunk in self.chunks]


def index_file(source: SourceFile, chunking: str) -> IndexedFile:
    has_parser = source.language in _PARSED
    parsed = parse(source.language, source.content) if has_parser else ParsedFile()
    if has_parser and chunking == "symbol":
        chunks = chunk_by_symbol(source.content, parsed)
    else:
        chunks = chunk_fixed(source.content)
    return IndexedFile(source, parsed, chunks)


def replace_index(
    session: Session,
    repo_id: uuid.UUID,
    files: list[IndexedFile],
    vectors: list[list[float]] | None,
) -> None:
    """Swap in a new index. The caller commits, so readers never see a half-written one."""
    file_rows: list[dict[str, Any]] = []
    symbol_rows: list[dict[str, Any]] = []
    chunk_rows: list[dict[str, Any]] = []
    symbol_ids: dict[graph.SymbolRef, uuid.UUID] = {}
    file_ids: dict[str, uuid.UUID] = {}
    remaining = iter(vectors) if vectors is not None else None

    for item in files:
        path = item.source.path
        raw = item.source.content.encode()
        file_id = file_ids[path] = uuid.uuid4()
        file_rows.append(
            {
                "id": file_id,
                "repo_id": repo_id,
                "path": path,
                "language": item.source.language,
                "sha": hashlib.sha256(raw).hexdigest(),
                "size_bytes": len(raw),
                "content": item.source.content,
            }
        )
        for index, symbol in enumerate(item.parsed.symbols):
            symbol_id = symbol_ids[path, index] = uuid.uuid4()
            symbol_rows.append(
                {
                    "id": symbol_id,
                    "file_id": file_id,
                    "parent_symbol_id": (
                        symbol_ids[path, symbol.parent] if symbol.parent is not None else None
                    ),
                    "name": symbol.name,
                    "kind": symbol.kind,
                    "signature": symbol.signature,
                    "docstring": symbol.docstring,
                    "start_line": symbol.start_line,
                    "end_line": symbol.end_line,
                }
            )
        for chunk in item.chunks:
            keywords = keyword_text(f"{item.header(chunk)}\n{chunk.content}")
            chunk_rows.append(
                {
                    "id": uuid.uuid4(),
                    "file_id": file_id,
                    "symbol_id": (
                        symbol_ids[path, chunk.symbol] if chunk.symbol is not None else None
                    ),
                    "start_line": chunk.start_line,
                    "end_line": chunk.end_line,
                    "content": chunk.content,
                    "embedding": next(remaining) if remaining is not None else None,
                    "keywords": keywords[:MAX_KEYWORD_CHARS],
                }
            )

    edge_rows = [
        {
            "id": uuid.uuid4(),
            "repo_id": repo_id,
            "file_id": file_ids[edge.path],
            "src_symbol_id": (
                symbol_ids[edge.path, edge.source] if edge.source is not None else None
            ),
            "dst_name": edge.dst_name,
            "dst_symbol_id": symbol_ids[edge.target] if edge.target is not None else None,
            "kind": edge.kind,
            "line": edge.line,
        }
        for edge in graph.build_edges({item.source.path: item.parsed for item in files})
    ]

    session.execute(delete(models.File).where(models.File.repo_id == repo_id))
    connection = session.connection()
    for table, rows in (
        (models.File.__table__, file_rows),
        (models.Symbol.__table__, symbol_rows),
        (models.Edge.__table__, edge_rows),
    ):
        if rows:
            connection.execute(insert(table), rows)  # type: ignore[arg-type]
    if chunk_rows:
        tsv = func.to_tsvector("english", bindparam("keywords"))
        connection.execute(insert(models.Chunk.__table__).values(tsv=tsv), chunk_rows)  # type: ignore[arg-type]
