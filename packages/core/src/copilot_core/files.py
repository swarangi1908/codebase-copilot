"""Decides which files of a clone are worth indexing, and reads them."""

import logging
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

logger = logging.getLogger(__name__)

# Languages with a parser are split by symbol; the rest are split by size.
PARSED_LANGUAGES = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
}
TEXT_LANGUAGES = {
    ".md": "markdown",
    ".rst": "rst",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".ini": "ini",
    ".cfg": "ini",
    ".sql": "sql",
    ".sh": "shell",
    ".html": "html",
    ".css": "css",
}
TEXT_NAMES = {"dockerfile": "dockerfile", "makefile": "makefile"}

VENDORED = {"node_modules", "vendor", "vendored", "_vendor", "third_party", "dist", "site-packages"}
LOCKFILES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml"}
MAX_AVERAGE_LINE = 500  # longer than this is minified or generated


@dataclass(frozen=True)
class SourceFile:
    path: str
    language: str
    content: str


def detect_language(path: str) -> str | None:
    """The language of a path we index, or None to skip it."""
    pure = PurePosixPath(path)
    name = pure.name.lower()
    if VENDORED.intersection(pure.parts[:-1]) or name in LOCKFILES or ".min." in name:
        return None
    return (
        PARSED_LANGUAGES.get(pure.suffix.lower())
        or TEXT_LANGUAGES.get(pure.suffix.lower())
        or TEXT_NAMES.get(name)
    )


def read_sources(root: Path, paths: list[str], *, max_bytes: int) -> list[SourceFile]:
    """Read the indexable files. `paths` are git-tracked, so .gitignore is already applied."""
    sources = []
    for path in sorted(paths):
        language = detect_language(path)
        full = root / path
        # Submodules are listed as directories, and we never follow a link out of the clone.
        if language is None or full.is_symlink() or not full.is_file():
            continue
        if full.stat().st_size > max_bytes:
            logger.info("Skipping %s: larger than %d bytes", path, max_bytes)
            continue
        raw = full.read_bytes()
        if b"\0" in raw:
            continue
        content = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
        if not content.strip():
            continue
        if len(content) / (content.count("\n") + 1) > MAX_AVERAGE_LINE:
            logger.info("Skipping %s: looks minified", path)
            continue
        sources.append(SourceFile(path, language, content))
    return sources
