import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


class CloneError(Exception):
    """A clone failure with a message that is safe to show to the user."""


@dataclass(frozen=True)
class ClonedRepo:
    path: Path
    commit_sha: str
    default_branch: str
    files: list[str]  # git-tracked paths, relative to `path`


def clone_repo(
    url: str, dest: Path, *, timeout: int, allowed_protocol: str = "https"
) -> ClonedRepo:
    """Shallow-clone a repo. Nothing from the repo is ever executed."""
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",  # fail on private repos instead of waiting for a password
        "GIT_ALLOW_PROTOCOL": allowed_protocol,
        "GIT_LFS_SKIP_SMUDGE": "1",
        "LC_ALL": "C",
    }

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args],
            env=env,
            timeout=timeout,
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        ).stdout

    try:
        git(
            "clone", "--depth", "1", "--no-tags",
            # Check symlinks out as plain files, so a repo cannot point us at files outside itself.
            "-c", "core.symlinks=false",
            "-c", "core.hooksPath=/dev/null",
            "--", url, str(dest),
        )  # fmt: skip
        sha = git("-C", str(dest), "rev-parse", "HEAD").strip()
        branch = git("-C", str(dest), "rev-parse", "--abbrev-ref", "HEAD").strip()
        files = git("-C", str(dest), "ls-files", "-z")
    except subprocess.TimeoutExpired as exc:
        raise CloneError(f"Cloning took longer than {timeout} seconds") from exc
    except subprocess.CalledProcessError as exc:
        raise CloneError(_explain(exc.stderr or "")) from exc
    return ClonedRepo(dest, sha, branch, files.split("\0")[:-1])


def _explain(stderr: str) -> str:
    if "could not read Username" in stderr or "not found" in stderr.lower():
        return "Repository not found, or it is private"
    if "ambiguous argument 'HEAD'" in stderr:
        return "Repository is empty"
    lines = stderr.strip().splitlines()
    return f"git failed: {lines[-1] if lines else 'unknown error'}"
