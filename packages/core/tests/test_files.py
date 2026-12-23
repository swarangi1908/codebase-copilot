from pathlib import Path

import pytest
from copilot_core.files import detect_language, read_sources


@pytest.mark.parametrize(
    ("path", "language"),
    [
        ("src/a.py", "python"),
        ("a.TSX", "tsx"),
        ("Dockerfile", "dockerfile"),
        ("web/node_modules/x/a.js", None),
        ("package-lock.json", None),
        ("uv.lock", None),
        ("jquery.min.js", None),
        ("logo.png", None),
        ("vendor.py", "python"),
    ],
)
def test_detect_language(path: str, language: str | None) -> None:
    assert detect_language(path) == language


def test_read_sources_skips_what_is_not_readable_code(tmp_path: Path) -> None:
    files = {
        "ok.py": b"\xef\xbb\xbfx = 1\r\n",
        "binary.py": b"\0\1",
        "empty.py": b"\n",
        "huge.py": b"x = 1\n" * 1000,
        "minified.js": b"a();" * 500,
    }
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    (tmp_path / "submodule.py").mkdir()
    found = read_sources(tmp_path, [*files, "submodule.py", "gone.py"], max_bytes=5000)
    assert [(source.path, source.content) for source in found] == [("ok.py", "x = 1\n")]
