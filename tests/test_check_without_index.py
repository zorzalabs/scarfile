"""`scarfile check` in a repository that was never scanned."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with one staged change and no index."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", "x = 1\n", "feat: add app")
    (path / "app.py").write_text("x = 2\n", encoding="utf-8")
    git(path, "add", "app.py")
    return path


def _check(repo: Path, *args: str) -> Result:
    return CliRunner().invoke(app, ["check", "--staged", "--repo", str(repo), *args])


def test_check_says_there_is_no_index(repo: Path) -> None:
    result = _check(repo)

    assert result.exit_code == 0, result.output
    assert "scarfile scan" in result.stderr
    assert "No scar warnings found" not in result.output


def test_strict_check_fails_without_an_index(repo: Path) -> None:
    result = _check(repo, "--strict")

    assert result.exit_code == 3, result.output
    assert "scarfile scan" in result.stderr


def test_strict_check_fails_without_an_index_when_nothing_is_staged(repo: Path) -> None:
    git(repo, "reset", "-q", "--hard")

    result = _check(repo, "--strict")

    assert result.exit_code == 3, result.output


def test_a_custom_index_path_that_does_not_exist_counts_as_no_index(repo: Path) -> None:
    CliRunner().invoke(app, ["scan", str(repo)])

    result = _check(repo, "--strict", "--db", str(repo / "typo.db"))

    assert result.exit_code == 3, result.output
    assert not (repo / "typo.db").exists()


def test_strict_check_passes_once_the_repository_is_scanned(repo: Path) -> None:
    CliRunner().invoke(app, ["scan", str(repo)])

    result = _check(repo, "--strict")

    assert result.exit_code == 0, result.output
    assert "No scar warnings found" in result.output


def test_pinned_rules_still_apply_without_an_index(repo: Path) -> None:
    CliRunner().invoke(app, ["pin", "app.py", "Keep x small", "--repo", str(repo)])

    relaxed = _check(repo)
    strict = _check(repo, "--strict")

    assert relaxed.exit_code == 0, relaxed.output
    assert strict.exit_code == 1, strict.output
    for result in (relaxed, strict):
        assert "Keep x small" in result.output
        assert "scarfile scan" in result.stderr
