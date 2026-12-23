"""The read-only tools an assistant uses to explore one indexed repo.

They only read the database, never a disk or the network, and only the repo they were made for.
Every line they show is recorded, so citations can be checked against what was really seen.
"""

import inspect
import logging
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from copilot_core.embeddings import Embedder
from copilot_core.models import Edge, File, Repo, Symbol
from copilot_core.search import search

logger = logging.getLogger(__name__)

MAX_LINES = 200
MAX_CHUNK_LINES = 80
MAX_LINE_CHARS = 400
MAX_DEFINITIONS = 5
MAX_CALLERS = 40
MAX_ENTRIES = 200


class ToolError(Exception):
    """Bad input, explained so the model can correct itself."""


class RepoTools:
    def __init__(self, session: Session, repo: Repo, embedder: Embedder | None) -> None:
        self._session = session
        self._repo = repo
        self._embedder = embedder
        self.seen: dict[str, set[int]] = defaultdict(set)  # path -> line numbers shown
        self._functions: dict[str, Callable[..., str]] = {
            "search_code": self.search_code,
            "get_symbol": self.get_symbol,
            "read_file": self.read_file,
            "find_callers": self.find_callers,
            "list_dir": self.list_dir,
        }

    def run(self, name: str, arguments: dict[str, Any]) -> str:
        """Run a tool the model asked for. Mistakes come back as text it can act on."""
        function = self._functions.get(name)
        if function is None:
            return f"Error: there is no tool called {name}"
        try:
            inspect.signature(function).bind(**arguments)
            return function(**arguments)
        except (ToolError, TypeError, ValueError) as exc:
            logger.info("Tool %s rejected %s: %s", name, arguments, exc)
            return f"Error: {exc}"

    def search_code(self, query: str, limit: int = 8) -> str:
        results = search(
            self._session,
            self._repo,
            str(query),
            embedder=self._embedder,
            limit=max(1, min(int(limit), 20)),
        )
        if not results:
            return "No matches."
        return "\n\n".join(
            self._show(result.path, result.start_line, result.content.split("\n"), MAX_CHUNK_LINES)
            for result in results
        )

    def get_symbol(self, name: str) -> str:
        found = self._definitions(name)
        if not found:
            return self._unknown_symbol(name)
        parts = []
        for symbol, file in found[:MAX_DEFINITIONS]:
            lines = file.content.split("\n")[symbol.start_line - 1 : symbol.end_line]
            shown = self._show(file.path, symbol.start_line, lines, MAX_CHUNK_LINES)
            parts.append(f"{symbol.kind} {symbol.name}\n{shown}")
        if len(found) > MAX_DEFINITIONS:
            others = ", ".join(f"{f.path}:{s.start_line}" for s, f in found[MAX_DEFINITIONS:][:20])
            parts.append(f"Also defined at: {others}")
        return "\n\n".join(parts)

    def read_file(self, path: str, start: int = 1, end: int | None = None) -> str:
        file = self._session.scalar(
            select(File).where(
                File.repo_id == self._repo.id, File.path == str(path).removeprefix("./")
            )
        )
        if file is None:
            raise ToolError(f"{path} is not an indexed file. Use list_dir to see what exists.")
        lines = file.content.split("\n")
        first = max(1, int(start))
        last = min(len(lines), int(end) if end is not None else first + MAX_LINES - 1)
        if first > last:
            raise ToolError(f"{file.path} has {len(lines)} lines; asked for {start}-{end}")
        shown = self._show(file.path, first, lines[first - 1 : last], MAX_LINES)
        return f"{shown}\n({len(lines)} lines in total)"

    def find_callers(self, name: str) -> str:
        found = self._definitions(name)
        short = _last_part(name)
        source = aliased(Symbol)
        rows = self._session.execute(
            select(Edge, File, source.name)
            .join(File, Edge.file_id == File.id)
            .outerjoin(source, Edge.src_symbol_id == source.id)
            .where(
                Edge.repo_id == self._repo.id,
                or_(
                    Edge.dst_symbol_id.in_([symbol.id for symbol, _ in found]),
                    (Edge.dst_symbol_id.is_(None))
                    & (Edge.dst_name == short)
                    & (Edge.kind == "calls"),
                ),
            )
            .order_by(Edge.dst_symbol_id.is_(None), Edge.kind, File.path, Edge.line)
        ).all()
        if not rows:
            return "No callers found." if found else self._unknown_symbol(name)
        output = []
        for edge, file, caller in rows[:MAX_CALLERS]:
            verb = "imports" if edge.kind == "imports" else "calls"
            # Links are made by name, so say which ones are only a guess.
            certainty = "" if edge.dst_symbol_id else " (possible: same name, target not resolved)"
            line = file.content.split("\n")[edge.line - 1]
            output.append(f"{caller or 'module level'} {verb} it{certainty}")
            output.append(self._show(file.path, edge.line, [line], 1))
        if len(rows) > MAX_CALLERS:
            output.append(f"... and {len(rows) - MAX_CALLERS} more")
        return "\n".join(output)

    def list_dir(self, path: str = "") -> str:
        folder = str(path).strip("/").removeprefix("./")
        prefix = "" if folder in ("", ".") else f"{folder}/"
        paths = self._session.scalars(
            select(File.path)
            .where(File.repo_id == self._repo.id, File.path.startswith(prefix, autoescape=True))
            .order_by(File.path)
        )
        entries = dict.fromkeys(
            head + ("/" if slash else "")
            for head, slash, _ in (p.removeprefix(prefix).partition("/") for p in paths)
        )
        if not entries:
            raise ToolError(f"No indexed files under {path}")
        listed = sorted(entries, key=lambda entry: (not entry.endswith("/"), entry))
        more = f"\n... and {len(listed) - MAX_ENTRIES} more" if len(listed) > MAX_ENTRIES else ""
        return "\n".join(listed[:MAX_ENTRIES]) + more

    def _show(self, path: str, start: int, lines: list[str], limit: int) -> str:
        """Numbered lines under a path:start-end heading, which is also the citation format."""
        shown = lines[:limit]
        end = start + len(shown) - 1
        self.seen[path].update(range(start, end + 1))
        numbered = [
            f"{number}| {line[:MAX_LINE_CHARS]}" for number, line in enumerate(shown, start=start)
        ]
        if len(lines) > limit:
            numbered.append(f"... continues to line {start + len(lines) - 1}; use read_file")
        return "\n".join([f"{path}:{start}-{end}", *numbered])

    def _definitions(self, name: str) -> list[tuple[Symbol, File]]:
        """Symbols with this name. "Store.get" means the `get` inside `Store`."""
        parts = str(name).replace("::", ".").replace("#", ".").strip("(). ").split(".")
        statement = (
            select(Symbol, File)
            .join(File, Symbol.file_id == File.id)
            .where(File.repo_id == self._repo.id, Symbol.name == parts[-1])
            .order_by(File.path, Symbol.start_line)
        )
        if len(parts) > 1:
            parent = aliased(Symbol)
            scoped = statement.join(parent, Symbol.parent_symbol_id == parent.id).where(
                parent.name == parts[-2]
            )
            rows = self._session.execute(scoped).all()
            if rows:
                return [(symbol, file) for symbol, file in rows]
        return [(symbol, file) for symbol, file in self._session.execute(statement)]

    def _unknown_symbol(self, name: str) -> str:
        similar = self._session.scalars(
            select(Symbol.name)
            .join(File, Symbol.file_id == File.id)
            .where(
                File.repo_id == self._repo.id,
                func.lower(Symbol.name).contains(_last_part(name).lower(), autoescape=True),
            )
            .distinct()
            .order_by(Symbol.name)
            .limit(10)
        ).all()
        hint = f" Similar names: {', '.join(similar)}." if similar else ""
        return f"No symbol called {name} is defined in this repo.{hint}"


def _last_part(name: str) -> str:
    return str(name).replace("::", ".").replace("#", ".").strip("(). ").split(".")[-1]


def _declare(name: str, description: str, required: list[str], fields: dict[str, Any]) -> Any:
    return {
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": fields, "required": required},
    }


def _string(description: str) -> dict[str, str]:
    return {"type": "string", "description": description}


def _integer(description: str) -> dict[str, str]:
    return {"type": "integer", "description": description}


_SYMBOL_NAME = _string("For example validate_token, or Store.get for a method")

TOOL_DECLARATIONS: list[dict[str, Any]] = [
    _declare(
        "search_code",
        "Search the repo by meaning, keyword and symbol name. Returns the best matching code.",
        ["query"],
        {
            "query": _string("What to look for: a question, words or an identifier"),
            "limit": _integer("How many results, 1 to 20. Default 8"),
        },
    ),
    _declare(
        "get_symbol",
        "Get the definition of a function, class or method by its exact name.",
        ["name"],
        {"name": _SYMBOL_NAME},
    ),
    _declare(
        "read_file",
        f"Read lines of a file, at most {MAX_LINES} at a time.",
        ["path"],
        {
            "path": _string("Path from the repo root"),
            "start": _integer("First line. Default 1"),
            "end": _integer("Last line, inclusive"),
        },
    ),
    _declare(
        "find_callers",
        "Find every place that calls or imports a function, class or method.",
        ["name"],
        {"name": _SYMBOL_NAME},
    ),
    _declare(
        "list_dir",
        "List the files and folders in a folder.",
        [],
        {"path": _string("Folder path from the repo root. Leave out for the root")},
    ),
]
