"""Tests for scanning a repository that already has an index."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.git_batch import GitBatch
from scarfile.store import ScarStore

runner = CliRunner()


def _scan(repo: Path, *options: str) -> None:
    result = runner.invoke(app, ["scan", str(repo), *options])
    assert result.exit_code == 0, result.output


def _subjects(repo: Path) -> set[str]:
    with ScarStore(repo / ".scarfile" / "scarfile.db") as store:
        return {detail.commit_subject for detail in store.get_all_invariants()}


def test_a_commit_that_was_amended_leaves_no_scar(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", "one\n", "Fix the first crash")
    commit_file(repo, "app.py", "two\n", "Fix the secnod crash")
    _scan(repo)
    git(repo, "commit", "--amend", "-m", "Fix the second crash")
    _scan(repo)

    assert _subjects(repo) == {"Fix the first crash", "Fix the second crash"}


def test_a_scan_of_the_newest_commits_keeps_the_older_ones(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", "one\n", "Fix the first crash")
    _scan(repo)
    commit_file(repo, "app.py", "two\n", "Fix the second crash")
    _scan(repo, "--max-commits", "1")
    assert _subjects(repo) == {"Fix the first crash", "Fix the second crash"}

    _scan(repo, "--max-commits", "1", "--reset")
    assert _subjects(repo) == {"Fix the second crash"}


def test_a_second_scan_only_looks_at_new_commits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked_at: list[str] = []
    read_diff = GitBatch.read_diff

    def spy(self: GitBatch, commit_hash: str, options: list[str]) -> bytes:
        looked_at.append(commit_hash)
        return read_diff(self, commit_hash, options)

    monkeypatch.setattr(GitBatch, "read_diff", spy)
    repo = init_repo(tmp_path / "repo")
    first = commit_file(repo, "app.py", "def f():\n    return 1\n", "Fix the first crash")
    _scan(repo)
    assert looked_at == [first]

    looked_at.clear()
    second = commit_file(repo, "app.py", "def f():\n    return 2\n", "Fix the second crash")
    _scan(repo)
    assert looked_at == [second]

    looked_at.clear()
    _scan(repo)
    assert looked_at == []

    _scan(repo, "--reset")
    assert looked_at == [second, first]
