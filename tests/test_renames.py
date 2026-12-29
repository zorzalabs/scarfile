"""Scars stay findable under the names a file had before."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner, Result

from scarfile.checker import check_repository
from scarfile.cli import app
from scarfile.git_miner import mine_repository
from scarfile.mcp_server import check_symbol_invariants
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


def _pin(repo: Path, target: str) -> None:
    result = CliRunner().invoke(app, ["pin", target, "Keep the name", "--repo", str(repo)])
    assert result.exit_code == 0, result.output


def _edit(repo: Path, rel_path: str, old: str, new: str) -> None:
    path = repo / rel_path
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


@pytest.mark.parametrize("staged", [False, True])
def test_check_applies_a_rule_pinned_before_the_rename(repo: Path, staged: bool) -> None:
    _pin(repo, "a.py::load")
    CliRunner().invoke(app, ["scan", str(repo)])
    _edit(repo, "lib/c.py", "return 1", "return 2")
    if staged:
        git(repo, "add", "lib/c.py")

    warnings = check_repository(repo, staged=staged).warnings

    rules = [warning for warning in warnings if warning.kind == "pinned_rule"]
    assert [rule.symbol_id for rule in rules] == ["lib/c.py::load"]


def test_a_rule_does_not_move_when_its_path_exists_again(repo: Path) -> None:
    commit_file(repo, "a.py", SOURCE, "feat: add another storage")
    _pin(repo, "a.py::load")
    CliRunner().invoke(app, ["scan", str(repo)])
    _edit(repo, "lib/c.py", "return 1", "return 2")

    assert all(warning.kind == "invariant" for warning in check_repository(repo).warnings)


def test_explain_and_mcp_apply_a_rule_pinned_before_the_rename(repo: Path) -> None:
    _pin(repo, "a.py::load")

    assert "Keep the name" in _explain(repo, "lib/c.py::load").output
    answer = check_symbol_invariants("lib/c.py", "load", repo_path=str(repo))
    assert [rule["symbol_id"] for rule in answer["pinned_rules"]] == ["lib/c.py::load"]


def test_check_keeps_scars_and_rules_of_a_file_renamed_in_the_same_change(repo: Path) -> None:
    _pin(repo, "lib/c.py::load")
    CliRunner().invoke(app, ["scan", str(repo)])
    git(repo, "mv", "lib/c.py", "lib/größe d.py")
    _edit(repo, "lib/größe d.py", "return 1", "return 2")
    git(repo, "add", "-A", "lib")

    warnings = check_repository(repo, staged=True).warnings

    assert [warning.kind for warning in warnings] == ["pinned_rule", "invariant"]
    assert {warning.symbol_id for warning in warnings} == {"lib/größe d.py::load"}
