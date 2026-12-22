import pytest
from copilot_core.github import parse_github_url


@pytest.mark.parametrize(
    "raw",
    [
        "https://github.com/Pallets/Flask",
        "https://github.com/pallets/flask.git",
        " github.com/pallets/flask/ ",
        "https://www.github.com/pallets/flask",
    ],
)
def test_equivalent_urls_become_one(raw: str) -> None:
    assert parse_github_url(raw).url == "https://github.com/pallets/flask"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "https://github.com/pallets",
        "https://github.com/a/..",
        "https://gitlab.com/a/b",
        "https://github.com.evil.com/a/b",
        "https://user:token@github.com/a/b",
        "https://github.com/a/b?x=1",
        "file:///etc/passwd",
        "--upload-pack=touch /tmp/x",
        "ext::sh -c id",
    ],
)
def test_other_input_is_rejected(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_github_url(raw)
