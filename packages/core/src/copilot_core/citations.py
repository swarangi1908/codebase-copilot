"""Checks the citations in an answer while it streams.

A citation survives only if its file exists and the agent was shown those lines. Its range is
trimmed to the lines that were shown, so it never points at code the agent did not see.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from copilot_core.files import PARSED_LANGUAGES, TEXT_LANGUAGES

_CITATION = re.compile(
    r"(?P<before>[ \t]*)(?P<open>[`\[]*)(?P<path>[^\s`:,;()\"'<>]+):"
    r"L?(?P<start>\d+)(?:[-\u2013]L?(?P<end>\d+))?(?P<close>[`\]]*)"
)
_EXTENSIONS = {*PARSED_LANGUAGES, *TEXT_LANGUAGES}
_SPLIT = re.compile(r"\s(?=\S*$)")


@dataclass(frozen=True, order=True)
class Citation:
    path: str
    start_line: int
    end_line: int


class CitationFilter:
    """Feed it text as it arrives. It returns text that is safe to show."""

    def __init__(self, seen: Mapping[str, set[int]]) -> None:
        self._seen = seen
        self._pending = ""
        self.citations: dict[Citation, None] = {}  # in order, without duplicates
        self.removed = 0

    def feed(self, text: str) -> str:
        """Hold back the last word, since a citation may still be arriving."""
        self._pending += text
        split = _SPLIT.search(self._pending)
        if split is None:
            return ""
        # Keep the space too: it goes away if the citation after it does.
        ready, self._pending = self._pending[: split.start()], self._pending[split.start() :]
        return self._check(ready)

    def finish(self) -> str:
        ready, self._pending = self._pending, ""
        return self._check(ready)

    def _check(self, text: str) -> str:
        return _CITATION.sub(self._replace, text)

    def _replace(self, match: re.Match[str]) -> str:
        written = match["path"]
        path = self._resolve(written)
        if path is None:
            if PurePosixPath(written).suffix.lower() not in _EXTENSIONS:
                return match[0]  # not a citation: localhost:8000, 12:30
            self.removed += 1
            return ""
        start = int(match["start"])
        end = int(match["end"] or start)
        lines = [n for n in self._seen[path] if start <= n <= end]
        if not lines:
            self.removed += 1
            return ""
        citation = Citation(path, min(lines), max(lines))
        self.citations[citation] = None
        return f"{match['before']}[{path}:{citation.start_line}-{citation.end_line}]"

    def _resolve(self, written: str) -> str | None:
        """The seen file a citation means. Models sometimes shorten a path to its last part."""
        path = written
        while path not in self._seen and path.startswith("["):  # but keep app/[id]/page.tsx
            path = path[1:]
        path = path.removeprefix("./")
        if path in self._seen:
            return path
        matches = [seen for seen in self._seen if seen.endswith(f"/{path}")]
        return matches[0] if len(matches) == 1 else None
