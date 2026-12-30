"""Tests for reading the git history while git is still writing it."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo

from scarfile import git_miner
from scarfile.git_miner import GitMinerError, mine_repository


@pytest.mark.parametrize("block_size", [1, 7, 64 * 1024])
def test_commits_are_whole_wherever_the_output_is_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, block_size: int
) -> None:
    monkeypatch.setattr(git_miner, "_STREAM_BLOCK_SIZE", block_size)
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "zażółć.py", "one\n", "Fix the gęślą crash", body="Zażółć\n\njaźń")
    commit_file(repo, "app.py", "two\n", "Add app 🚀")

    newest, oldest = mine_repository(repo).commits

    assert (newest.subject, newest.canonical_files) == ("Add app 🚀", ("app.py",))
    assert (oldest.subject, oldest.body) == ("Fix the gęślą crash", "Zażółć\n\njaźń")
    assert oldest.canonical_files == ("zażółć.py",)


def test_history_that_breaks_off_is_an_error_not_a_short_history(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    lost = commit_file(repo, "app.py", "one\n", "Add app")
    commit_file(repo, "app.py", "two\n", "Fix a crash")
    path = repo / ".git" / "objects" / lost[:2] / lost[2:]
    path.chmod(0o644)
    path.unlink()

    with pytest.raises(GitMinerError, match="git log failed"):
        mine_repository(repo)
    assert git(repo, "status", "--short") == ""
