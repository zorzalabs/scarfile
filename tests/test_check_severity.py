"""`scarfile check --min-severity` decides which warnings fail a strict check."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app

SOURCE = "def load():\n    return 1\n"


def _repo(tmp_path: Path, subject: str) -> Path:
    """A scanned repository with one scar on `load`, and a change to it."""
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", SOURCE, "feat: add load")
    commit_file(repo, "app.py", SOURCE.replace("1", "2"), subject)
    CliRunner().invoke(app, ["scan", str(repo)])
    (repo / "app.py").write_text(SOURCE.replace("1", "3"), encoding="utf-8")
    return repo


def _check(repo: Path, *args: str) -> Result:
    return CliRunner().invoke(app, ["check", "--repo", str(repo), *args])


@pytest.mark.parametrize(
    ("subject", "highest_that_fails"),
    [
        ("fix: wrong number", "low"),
        ("hotfix: wrong number", "medium"),
        ("fix: race condition in load", "high"),
    ],
)
def test_only_warnings_that_serious_fail(
    tmp_path: Path, subject: str, highest_that_fails: str
) -> None:
    repo = _repo(tmp_path, subject)
    levels = ["low", "medium", "high", "critical"]

    for position, level in enumerate(levels):
        result = _check(repo, "--strict", "--min-severity", level)

        fails = position <= levels.index(highest_that_fails)
        assert result.exit_code == int(fails), (level, result.output)
        assert "app.py::load" in result.output
        assert ("the check passes" in result.output) is not fails


def test_pinned_rules_always_fail(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "fix: wrong number")
    CliRunner().invoke(app, ["pin", "app.py::load", "Keep it", "--repo", str(repo)])

    assert _check(repo, "--strict", "--min-severity", "critical").exit_code == 1


def test_it_changes_nothing_without_strict(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "fix: wrong number")

    result = _check(repo, "--min-severity", "high")

    assert result.exit_code == 0
    assert result.output == _check(repo).output


def test_a_missing_index_still_fails(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "fix: wrong number")

    result = _check(repo, "--strict", "--min-severity", "high", "--db", str(tmp_path / "no.db"))

    assert result.exit_code == 3
