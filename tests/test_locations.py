"""Commands work from subdirectories and in linked worktrees."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app
from scarfile.mcp_server import check_symbol_invariants


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = init_repo(tmp_path / "repo")
    commit_file(path, "src/app.py", "def f():\n    return 1\n", "feat: add app")
    commit_file(path, "src/app.py", "def f():\n    return 2\n", "fix: wrong number")
    return path


def _run(*args: str) -> Result:
    result = CliRunner().invoke(app, list(args), env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return result


def test_commands_work_from_a_subdirectory(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo / "src")

    _run("scan")
    _run("pin", "app.py::f", "Never return 1")
    (repo / "src/app.py").write_text("def f():\n    return 3\n", encoding="utf-8")

    assert (repo / ".scarfile/scarfile.db").is_file()
    assert "fix: wrong number" in _run("explain", "app.py").output
    check = _run("check").output
    assert "src/app.py::f" in check
    assert "Never return 1" in check


def test_absolute_paths_work_from_anywhere(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    _run("scan", str(repo))

    output = _run("explain", str(repo / "src" / "app.py"), "--repo", str(repo)).output

    assert output.startswith("src/app.py: ")
    assert "fix: wrong number" in output


def test_mcp_accepts_absolute_paths(repo: Path) -> None:
    _run("scan", str(repo))
    absolute = str(repo / "src" / "app.py")

    for file_path in (absolute, f"{absolute}::f"):
        answer = check_symbol_invariants(file_path, repo_path=str(repo))
        assert answer["file_path"] == "src/app.py"
        assert answer["total_count"] == 1


def test_a_linked_worktree_has_its_own_index(repo: Path, tmp_path: Path) -> None:
    worktree = tmp_path / "worktree"
    git(repo, "worktree", "add", "-q", str(worktree), "-b", "topic")

    _run("scan", str(worktree))
    (worktree / "src/app.py").write_text("def f():\n    return 3\n", encoding="utf-8")

    assert "fix: wrong number" in _run("check", "--repo", str(worktree)).output
    assert (worktree / ".scarfile/scarfile.db").is_file()
    assert not (repo / ".scarfile").exists()
