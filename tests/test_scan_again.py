"""Tests for scanning a repository that already has an index."""

from __future__ import annotations

from pathlib import Path

from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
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
