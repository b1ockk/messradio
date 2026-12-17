"""Tests for git revision lookup."""

from messradio.revision import read_revision


def test_read_revision_uses_the_injected_git_output() -> None:
    answers = {
        ("rev-parse", "--abbrev-ref", "HEAD"): "main\n",
        ("rev-parse", "HEAD"): "abc123\n",
        ("log", "-1", "--format=%B"): "fix radio\n",
    }
    revision = read_revision(run=lambda *args: answers[args])
    assert revision.branch == "main"
    assert revision.commit == "abc123"
    assert revision.message == "fix radio"


def test_read_revision_uses_unknown_when_git_is_empty() -> None:
    revision = read_revision(run=lambda *_args: "")
    assert revision.branch == "unknown"
    assert revision.commit == "unknown"
    assert revision.message == "unknown"
