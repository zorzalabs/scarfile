"""Scars stay findable under the names a file had before."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app
from scarfile.git_miner import mine_repository
from scarfile.store import DEFAULT_DB_RELATIVE_PATH, ScarStore

SOURCE = "def load(name):\n    return name\n\n\ndef save(name):\n    return name\n"


def _rename(repo: Path, old: str, new: str) -> None:
    (repo / new).parent.mkdir(parents=True, exist_ok=True)
    git(repo, "mv", old, new)
    git(repo, "commit", "-m", f"refactor: move {old}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository where `a.py` had a fix, then became `b.py` and `lib/c.py`."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "a.py", SOURCE, "feat: add storage")
    commit_file(path, "a.py", SOURCE.replace("return", "return 1 and", 1), "fix: wrong name")
    _rename(path, "a.py", "b.py")
    _rename(path, "b.py", "lib/c.py")
    return path


def _explain(repo: Path, *args: str) -> Result:
    CliRunner().invoke(app, ["scan", str(repo)])
    result = CliRunner().invoke(app, ["explain", *args, "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    return result


def test_mining_reports_where_renamed_files_are_now(repo: Path) -> None:
    assert mine_repository(repo).renames == {"a.py": "lib/c.py", "b.py": "lib/c.py"}


def test_a_file_renamed_back_is_not_a_rename(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "a.py", SOURCE, "feat: add storage")
    _rename(repo, "a.py", "b.py")
    _rename(repo, "b.py", "a.py")

    assert mine_repository(repo).renames == {"b.py": "a.py"}


def test_the_index_knows_old_and_new_paths(repo: Path) -> None:
    _explain(repo, "lib/c.py")

    with ScarStore(repo / DEFAULT_DB_RELATIVE_PATH) as store:
        assert store.get_current_path("./a.py") == "lib/c.py"
        assert store.get_current_path("other.py") == "other.py"
        assert store.get_old_paths("lib/c.py") == ["a.py", "b.py"]
        store.clear()
        assert store.get_old_paths("lib/c.py") == []


@pytest.mark.parametrize("target", ["a.py", "b.py", "a.py::load"])
def test_explain_finds_scars_under_an_old_name(repo: Path, target: str) -> None:
    output = _explain(repo, target).output

    assert "is now lib/c.py" in output
    assert "fix: wrong name" in output


def test_a_new_file_with_an_old_name_shows_its_own_scars(repo: Path) -> None:
    commit_file(repo, "a.py", "x = 1\n", "feat: add settings")
    commit_file(repo, "a.py", "x = 2\n", "fix: wrong default")

    output = _explain(repo, "a.py").output

    assert "fix: wrong default" in output
    assert "fix: wrong name" not in output
