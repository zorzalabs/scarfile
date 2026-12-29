"""`scarfile check --base` compares a branch with the one it came from."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner, Result

from scarfile.checker import check_repository
from scarfile.cli import app

SOURCE = "def load(name):\n    return name\n\n\ndef save(name):\n    return name\n"
FIXED = SOURCE.replace("return name", "return name.strip()", 1)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository on a new branch `work`, where `load` has a scar on `main`."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add storage")
    commit_file(path, "app.py", FIXED, "fix: names with spaces")
    git(path, "switch", "-c", "work")
    return path


def _scan(repo: Path) -> None:
    result = CliRunner().invoke(app, ["scan", str(repo)])
    assert result.exit_code == 0, result.output


def _check(repo: Path, *args: str) -> Result:
    return CliRunner().invoke(app, ["check", "--repo", str(repo), *args])


def test_commits_of_the_branch_are_checked(repo: Path) -> None:
    commit_file(repo, "app.py", FIXED.replace("strip()", "lower()"), "refactor: lower case")
    _scan(repo)

    assert _check(repo, "--strict").exit_code == 0
    result = _check(repo, "--strict", "--base", "main")

    assert result.exit_code == 1, result.output
    assert "app.py::load" in result.output
    assert "branch diff against main" in result.output


def test_uncommitted_changes_are_left_out(repo: Path) -> None:
    _scan(repo)
    (repo / "app.py").write_text(FIXED.replace("strip()", "lower()"), encoding="utf-8")

    result = _check(repo, "--strict", "--base", "main")

    assert result.exit_code == 0, result.output
    assert "No modified files" in result.output


def test_a_fix_on_the_branch_does_not_warn_about_itself(repo: Path) -> None:
    commit_file(repo, "app.py", FIXED.replace("name\n", "name or 1\n"), "fix: empty names in save")
    _scan(repo)

    assert not check_repository(repo, base="main").has_warnings


def test_new_commits_on_the_base_branch_are_not_part_of_the_change(repo: Path) -> None:
    commit_file(repo, "new.py", "x = 1\n", "feat: add new")
    git(repo, "switch", "main")
    commit_file(repo, "app.py", FIXED.replace("strip()", "lower()"), "refactor: lower case")
    git(repo, "switch", "work")
    _scan(repo)

    assert [target.file_path for target in check_repository(repo, base="main").targets] == ["new.py"]


def test_the_merge_commit_github_checks_out_works_too(repo: Path) -> None:
    commit_file(repo, "app.py", FIXED.replace("strip()", "lower()"), "fix: lower case")
    git(repo, "switch", "main")
    commit_file(repo, "new.py", "x = 1\n", "feat: add new")
    git(repo, "switch", "--detach", "main")
    git(repo, "merge", "--no-ff", "-m", "Merge work into main", "work")
    _scan(repo)

    result = check_repository(repo, base="main")

    assert [target.file_path for target in result.targets] == ["app.py"]
    assert ["spaces" in warning.message for warning in result.warnings] == [True]


def test_a_rename_on_the_branch_keeps_scars_and_rules(repo: Path) -> None:
    CliRunner().invoke(app, ["pin", "app.py::load", "Keep the name", "--repo", str(repo)])
    _scan(repo)
    git(repo, "mv", "app.py", "storage.py")
    (repo / "storage.py").write_text(FIXED.replace("strip()", "lower()"), encoding="utf-8")
    git(repo, "commit", "-am", "refactor: move storage")

    for _ in ("index from before the rename", "index from after it"):
        result = check_repository(repo, base="main")
        assert [warning.kind for warning in result.warnings] == ["pinned_rule", "invariant"]
        assert {warning.symbol_id for warning in result.warnings} == {"storage.py::load"}
        assert result.orphaned_rules == ()
        _scan(repo)


@pytest.mark.parametrize("name", ["missing", "--help"])
def test_an_unknown_base_is_named(repo: Path, name: str) -> None:
    result = _check(repo, f"--base={name}")

    assert result.exit_code == 1, result.output
    assert f"no branch or commit called {name}." in result.stderr
    assert "fetch-depth" not in result.stderr


def test_a_base_without_a_common_commit_is_named(repo: Path) -> None:
    git(repo, "switch", "--orphan", "island")
    commit_file(repo, "island.py", "x = 1\n", "feat: add island")

    result = _check(repo, "--base", "main")

    assert result.exit_code == 1, result.output
    assert "no commit in common" in result.stderr


def test_a_shallow_clone_says_how_to_get_the_history(repo: Path, tmp_path: Path) -> None:
    git(tmp_path, "clone", "--depth", "1", "--branch", "work", repo.as_uri(), "shallow")

    result = _check(tmp_path / "shallow", "--base", "origin/main")

    assert result.exit_code == 1, result.output
    assert "fetch-depth: 0" in result.stderr


def test_staged_and_base_do_not_mix(repo: Path) -> None:
    assert _check(repo, "--staged", "--base", "main").exit_code == 2
