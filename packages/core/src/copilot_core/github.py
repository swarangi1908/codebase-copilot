import re
from dataclasses import dataclass

_GITHUB_URL = re.compile(
    r"(?:https://)?(?:www\.)?github\.com/"
    r"(?P<owner>[a-z0-9](?:[a-z0-9-]{0,38}))/"
    r"(?P<name>[a-z0-9._-]{1,100}?)(?:\.git)?/?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class GitHubRepo:
    url: str
    name: str


def parse_github_url(raw: str) -> GitHubRepo:
    """Turn user input into one canonical https URL, or raise ValueError.

    This is a security boundary: only the URL built here is ever passed to git.
    """
    match = _GITHUB_URL.fullmatch(raw.strip())
    if match is None or match["name"] in {".", ".."}:
        raise ValueError("Enter a GitHub repository URL like https://github.com/owner/name")
    full_name = f"{match['owner']}/{match['name']}"
    # GitHub paths are case-insensitive, so lowercase the URL to avoid indexing a repo twice.
    return GitHubRepo(url=f"https://github.com/{full_name.lower()}", name=full_name)
