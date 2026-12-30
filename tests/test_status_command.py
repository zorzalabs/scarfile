"""Tests for `scarfile status`."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import _format_age, app

runner = CliRunner()


def _repo(tmp_path: Path) -> Path:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", "def f():\n    pass\n", "Fix a crash")
    return repo


def _scan(repo: Path) -> None:
    assert runner.invoke(app, ["scan", str(repo)]).exit_code == 0


def _status(repo: Path, exit_code: int = 0) -> str:
    result = runner.invoke(app, ["status", "--repo", str(repo)], env={"COLUMNS": "200"})
    assert result.exit_code == exit_code, result.output
    return result.output


def test_a_fresh_index_is_up_to_date(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scan(repo)
    output = _status(repo)
    assert "up to date" in output
    assert "just now" in output


def test_counts_the_commits_since_the_last_scan(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scan(repo)
    commit_file(repo, "app.py", "def f():\n    return 1\n", "Add a feature")
    commit_file(repo, "app.py", "def f():\n    return 2\n", "Add another feature")
    assert "it's 2 commits behind, so run `scarfile scan`" in _status(repo)

    _scan(repo)
    assert "up to date" in _status(repo)


def test_a_missing_index_says_what_to_run(tmp_path: Path) -> None:
    output = _status(_repo(tmp_path), exit_code=1)
    assert "Database not found" in output
    assert "scarfile scan" in output


def test_a_directory_without_git_is_an_error(tmp_path: Path) -> None:
    assert "Not a git repository" in _status(tmp_path, exit_code=1)


def test_an_index_from_before_the_first_commit_is_empty(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    _scan(repo)
    output = _status(repo)
    assert "never" in output
    assert "it's empty" in output


def test_an_index_from_another_version_has_to_be_rebuilt(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scan(repo)
    with closing(sqlite3.connect(repo / ".scarfile" / "scarfile.db")) as connection:
        connection.execute("PRAGMA user_version = 1")
    assert "another version of scarfile made it" in _status(repo)


def test_a_rewritten_history_is_not_up_to_date(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scan(repo)
    git(repo, "commit", "--amend", "-m", "Fix the crash")
    assert "none of the latest commits are in it" in _status(repo)


@pytest.mark.parametrize(
    ("age", "text"),
    [
        (timedelta(seconds=-5), "just now"),
        (timedelta(seconds=50), "just now"),
        (timedelta(minutes=1), "1 minute ago"),
        (timedelta(hours=5, minutes=50), "5 hours ago"),
        (timedelta(days=40), "40 days ago"),
    ],
)
def test_ages_use_the_largest_unit(age: timedelta, text: str) -> None:
    assert _format_age(datetime.now(UTC) - age) == text
