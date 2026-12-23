import re

import pytest
from copilot_core.chunking import (
    MAX_CHARS,
    chunk_by_symbol,
    chunk_fixed,
    describe,
    keyword_text,
)
from copilot_core.parsing import parse

SOURCE = '''\
import os

LIMIT = 3


class Store:
    """Keeps things."""

    size = 1

    # Fetches.
    def get(self):
        def inner():
            pass
        return inner


def main():
    pass
'''


def test_chunks_follow_symbols() -> None:
    parsed = parse("python", SOURCE)
    chunks = chunk_by_symbol(SOURCE, parsed)
    assert [
        (c.start_line, c.end_line, parsed.symbols[c.symbol].name if c.symbol is not None else None)
        for c in chunks
    ] == [(1, 3, None), (6, 9, "Store"), (11, 15, "get"), (18, 19, "main")]
    assert describe("a.py", parsed.symbols, chunks[2].symbol) == "a.py Store.get def get(self)"


LONG = "def big():\n" + "".join(
    f"    if x{i}:\n        call_{i}()\n        other_{i}()\n\n" for i in range(400)
)


@pytest.mark.parametrize("content", [SOURCE, LONG, "x = 1\n" * 500, "y" * 9000 + "\nz = 1"])
def test_no_line_is_lost_and_citations_are_exact(content: str) -> None:
    lines = content.split("\n")
    for chunks in (chunk_by_symbol(content, parse("python", content)), chunk_fixed(content)):
        seen: set[int] = set()
        for chunk in chunks:
            assert chunk.content == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
            assert len(chunk.content) <= MAX_CHARS or chunk.start_line == chunk.end_line
            seen.update(range(chunk.start_line, chunk.end_line + 1))
        words = {number for number, line in enumerate(lines, 1) if re.search(r"\w", line)}
        assert words <= seen


def test_long_functions_are_cut_between_blocks() -> None:
    chunks = chunk_by_symbol(LONG, parse("python", LONG))
    assert len(chunks) > 1
    assert all(chunk.symbol == 0 for chunk in chunks)
    assert all("other_" in chunk.content.split("\n")[-1] for chunk in chunks)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("validateToken", "validate token validatetoken"),
        ("validate_token", "validate token validatetoken"),
        ("HTTPServer2", "http server 2 httpserver2"),
        ("a.b()", "a b"),
    ],
)
def test_keyword_text(text: str, expected: str) -> None:
    assert keyword_text(text) == expected
