"""Tests for `scarfile check` with an index that is behind."""

from __future__ import annotations

import json
from pathlib import Path

from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import app

runner = CliRunner()


def _scanned_repo(tmp_path: Path) -> Path:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", "def f():\n    return 0\n", "Fix a crash")
    assert runner.invoke(app, ["scan", str(repo)]).exit_code == 0
    return repo


def _check(repo: Path, *options: str) -> tuple[str, str]:
    result = runner.invoke(app, ["check", "--repo", str(repo), *options], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return result.stdout, result.stderr


def test_says_how_far_the_index_is_behind(tmp_path: Path) -> None:
    repo = _scanned_repo(tmp_path)
    assert "Old index" not in _check(repo)[1]

    commit_file(repo, "app.py", "def f():\n    return 1\n", "Add a feature")
    assert "it's 1 commit behind" in _check(repo)[1]


def test_the_note_does_not_break_json(tmp_path: Path) -> None:
    repo = _scanned_repo(tmp_path)
    commit_file(repo, "app.py", "def f():\n    return 1\n", "Add a feature")
    stdout, stderr = _check(repo, "--format", "json")
    json.loads(stdout)
    assert "Old index" in stderr


def test_commits_of_the_checked_branch_do_not_count(tmp_path: Path) -> None:
    repo = _scanned_repo(tmp_path)
    git(repo, "switch", "-q", "-c", "topic")
    commit_file(repo, "app.py", "def f():\n    return 1\n", "Add a feature")
    assert "Old index" not in _check(repo, "--base", "main")[1]

    git(repo, "switch", "-q", "main")
    commit_file(repo, "other.py", "x = 1\n", "Add a module")
    git(repo, "switch", "-q", "topic")
    git(repo, "merge", "-q", "-m", "Merge main", "main")
    assert "it's 1 commit behind" in _check(repo, "--base", "main")[1]


def test_a_repository_without_commits_is_not_behind(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    assert runner.invoke(app, ["scan", str(repo)]).exit_code == 0
    assert "Old index" not in _check(repo)[1]
