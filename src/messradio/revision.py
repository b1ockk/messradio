"""Read the git revision of the working tree."""

import subprocess
from collections.abc import Callable
from dataclasses import dataclass

_UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class GitRevision:
    """Branch, commit id, and commit message."""

    branch: str
    commit: str
    message: str


def read_revision(run: Callable[..., str] | None = None) -> GitRevision:
    """Return the current branch, commit, and message.

    A missing git command or a non-repository returns ``unknown``.
    """
    git = _git if run is None else run
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip() or _UNKNOWN
    commit = git("rev-parse", "HEAD").strip() or _UNKNOWN
    message = git("log", "-1", "--format=%B").strip() or _UNKNOWN
    return GitRevision(branch=branch, commit=commit, message=message)


def _git(*args: str) -> str:
    """Run one git command. Failure returns an empty string."""
    try:
        result = subprocess.run(
            ["git", *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout
