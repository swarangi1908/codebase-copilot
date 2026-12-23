"""Splits files into the pieces that search returns. Every chunk is a whole range of lines."""

import re
from dataclasses import dataclass

from copilot_core.parsing import FUNCTION_KINDS, ParsedFile, Symbol

MAX_CHARS = 6000  # about 2,000 tokens, well inside the embedding model's 8,192
FIXED_LINES = 60
FIXED_OVERLAP = 10
SPLIT_OVERLAP = 3


@dataclass(frozen=True)
class Chunk:
    start_line: int  # 1-based and inclusive, like end_line
    end_line: int
    content: str
    symbol: int | None = None  # index into ParsedFile.symbols


def chunk_by_symbol(content: str, parsed: ParsedFile) -> list[Chunk]:
    """One chunk per outermost function or method, plus the class and module code around them."""
    lines = content.split("\n")
    symbols = parsed.symbols
    ranges: dict[tuple[int, int], int | None] = {}
    owner: list[int | None] = [None] * len(lines)
    covered = [False] * len(lines)

    for index, symbol in enumerate(symbols):
        start, end = symbol.chunk_start - 1, symbol.end_line
        if symbol.kind not in FUNCTION_KINDS:
            owner[start:end] = [index] * (end - start)
        elif not _inside_function(symbols, symbol):
            ranges.setdefault((start, end), index)
            covered[start:end] = [True] * (end - start)

    start = 0
    for end in range(1, len(lines) + 1):
        if end == len(lines) or (covered[end], owner[end]) != (covered[start], owner[start]):
            if not covered[start]:
                ranges.setdefault((start, end), owner[start])
            start = end

    return [
        chunk
        for (start, end), index in sorted(ranges.items(), key=lambda item: item[0])
        for chunk in _split(lines, start, end, index)
    ]


def chunk_fixed(content: str) -> list[Chunk]:
    """Overlapping windows of lines: for files without a parser, and the week 5 baseline."""
    lines = content.split("\n")
    chunks: list[Chunk] = []
    start = 0
    while start < len(lines):
        end = _fit(lines, start, min(start + FIXED_LINES, len(lines)))
        chunks += _make(lines, start, end, None)
        if end == len(lines):
            break
        start = max(end - FIXED_OVERLAP, start + 1)
    return chunks


def _inside_function(symbols: list[Symbol], symbol: Symbol) -> bool:
    parent = symbol.parent
    while parent is not None:
        if symbols[parent].kind in FUNCTION_KINDS:
            return True
        parent = symbols[parent].parent
    return False


def _fit(lines: list[str], start: int, end: int) -> int:
    """The furthest end that keeps the chunk under MAX_CHARS, but always at least one line."""
    size = 0
    for index in range(start, end):
        size += len(lines[index]) + 1
        if size > MAX_CHARS and index > start:
            return index
    return end


def _split(lines: list[str], start: int, end: int, symbol: int | None) -> list[Chunk]:
    chunks: list[Chunk] = []
    while True:
        cut = _fit(lines, start, end)
        if cut < end:
            # Prefer to cut where a block ends: the least indented line in the second half.
            options = [i for i in range((start + cut) // 2 + 1, cut + 1) if lines[i].strip()]
            if options:
                cut = min(options, key=lambda i: (_indent(lines[i]), -i))
        chunks += _make(lines, start, cut, symbol)
        if cut >= end:
            return chunks
        start = max(cut - SPLIT_OVERLAP, start + 1)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _make(lines: list[str], start: int, end: int, symbol: int | None) -> list[Chunk]:
    """A chunk without blank lines at its edges, or nothing if it has no words."""
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    content = "\n".join(lines[start:end])
    return [Chunk(start + 1, end, content, symbol)] if re.search(r"\w", content) else []


def describe(path: str, symbols: list[Symbol], index: int | None) -> str:
    """The header that lets a chunk make sense alone: its file, class and signature."""
    if index is None:
        return path
    names = []
    current: int | None = index
    while current is not None:
        names.append(symbols[current].name)
        current = symbols[current].parent
    return f"{path} {'.'.join(reversed(names))} {symbols[index].signature}"


_WORD = re.compile(r"\w+")
_WORD_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[^\W\d_A-Z]+|\d+")


def keyword_text(text: str) -> str:
    """Prepare text for PostgreSQL full-text search. Use it on queries too.

    validateToken and validate_token both become "validate token validatetoken", so either
    spelling, or a word from it, finds both.
    """
    words: list[str] = []
    for word in _WORD.findall(text):
        parts = [part.lower() for part in _WORD_PART.findall(word)]
        words += parts
        if len(parts) > 1:
            words.append("".join(parts))
    return " ".join(words)
