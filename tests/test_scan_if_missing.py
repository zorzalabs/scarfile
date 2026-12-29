"""`scarfile check --scan-if-missing` works in a fresh clone."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app
from scarfile.store import DEFAULT_DB_RELATIVE_PATH

SOURCE = "def load():\n    return 1\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository without an index, with a fix in `load` and a staged change to it."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add load")
    commit_file(path, "app.py", SOURCE.replace("1", "2"), "fix: wrong number")
    (path / "app.py").write_text(SOURCE.replace("1", "3"), encoding="utf-8")
    git(path, "add", "app.py")
    return path


def _check(repo: Path, *args: str) -> Result:
    command = ["check", "--staged", "--strict", "--scan-if-missing", "--repo", str(repo)]
    return CliRunner().invoke(app, [*command, *args])


def test_the_first_check_scans_and_finds_the_scar(repo: Path) -> None:
    result = _check(repo)

    assert result.exit_code == 1, result.output
    assert "fix: wrong number" in result.stdout
    assert "Found 1 scars in 2 commits" in result.stderr


def test_the_next_check_uses_the_index(repo: Path) -> None:
    _check(repo)
    index = repo / DEFAULT_DB_RELATIVE_PATH
    before = index.read_bytes()

    result = _check(repo)

    assert result.exit_code == 1
    assert "no index" not in result.stderr
    assert index.read_bytes() == before


def test_it_passes_when_nothing_matches(repo: Path) -> None:
    git(repo, "reset", "-q", "--hard")

    assert _check(repo).exit_code == 0


def test_the_first_commit_of_a_new_repository_passes_and_later_ones_are_checked(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path / "new")
    (repo / "app.py").write_text(SOURCE, encoding="utf-8")
    git(repo, "add", "app.py")
    first = _check(repo)
    assert first.exit_code == 0, first.output

    git(repo, "commit", "-m", "feat: add load")
    commit_file(repo, "app.py", SOURCE.replace("1", "2"), "fix: wrong number")
    (repo / "app.py").write_text(SOURCE.replace("1", "3"), encoding="utf-8")
    git(repo, "add", "app.py")

    assert _check(repo).exit_code == 1


def test_it_respects_the_ignore_file_and_db_option(repo: Path, tmp_path: Path) -> None:
    (repo / ".scarfile").mkdir()
    (repo / ".scarfile" / "ignore").write_text("app.py\n", encoding="utf-8")
    index = tmp_path / "elsewhere.db"

    assert _check(repo, "--db", str(index)).exit_code == 0
    assert index.exists()
    assert not (repo / DEFAULT_DB_RELATIVE_PATH).exists()


def test_json_stays_clean(repo: Path) -> None:
    data = json.loads(_check(repo, "--format", "json").stdout)

    assert data["scanned"] is True
    assert len(data["warnings"]) == 1


def test_outside_a_repository_it_fails_with_a_message(tmp_path: Path) -> None:
    result = _check(tmp_path)

    assert result.exit_code == 1
    assert "Not a git repository" in result.stderr
