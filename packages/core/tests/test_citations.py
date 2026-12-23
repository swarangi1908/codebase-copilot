import pytest
from copilot_core.citations import Citation, CitationFilter

SEEN = {
    "src/auth.py": set(range(10, 21)),
    "app/[id]/page.tsx": {1, 2, 3},
    "Dockerfile": {1, 2},
}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Tokens expire [src/auth.py:12-14].", "Tokens expire [src/auth.py:12-14]."),
        ("One line [src/auth.py:12]", "One line [src/auth.py:12-12]"),
        ("Trimmed [src/auth.py:1-12]", "Trimmed [src/auth.py:10-12]"),
        ("Bare `src/auth.py:12-14`, ok", "Bare [src/auth.py:12-14], ok"),
        ("Short [auth.py:12-14]", "Short [src/auth.py:12-14]"),
        ("Dash [src/auth.py:L12\u2013L14]", "Dash [src/auth.py:12-14]"),
        ("Route [app/[id]/page.tsx:1-3]", "Route [app/[id]/page.tsx:1-3]"),
        ("No extension [Dockerfile:1-2]", "No extension [Dockerfile:1-2]"),
        ("Two [src/auth.py:10-11, Dockerfile:1-2]", "Two [src/auth.py:10-11], [Dockerfile:1-2]"),
        # Lines or files the agent never saw.
        ("Unseen [src/auth.py:50-60].", "Unseen."),
        ("Invented [src/nope.py:1-5].", "Invented."),
        ("Backwards [src/auth.py:14-12].", "Backwards."),
        # Things that only look like citations.
        ("Open http://localhost:8000 at 12:30", "Open http://localhost:8000 at 12:30"),
        ("A list[str] and a [link](https://x.com)", "A list[str] and a [link](https://x.com)"),
    ],
)
def test_check(text: str, expected: str) -> None:
    whole = CitationFilter(SEEN)
    assert whole.feed(text) + whole.finish() == expected
    # The result must not depend on how the text was cut up on the way.
    by_letter = CitationFilter(SEEN)
    assert "".join(map(by_letter.feed, text)) + by_letter.finish() == expected


def test_records_each_valid_citation_once() -> None:
    checker = CitationFilter(SEEN)
    checker.feed("[src/auth.py:12-14] [nope.py:1-2] [src/auth.py:12-14] ")
    assert list(checker.citations) == [Citation("src/auth.py", 12, 14)]
    assert checker.removed == 1
