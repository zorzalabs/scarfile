"""Every MCP answer starts with a sentence or two about what broke and what to keep."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import (
    check_diff_risk,
    check_symbol_invariants,
    search_repo_scars,
)

SOURCE = "class Box:\n    size = 1\n\n    def load(self):\n        return 2\n\n\ndef free():\n    return 3\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """An unscanned repository with a fix in `Box`, and a fix and a revert in `Box.load`."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add box")
    commit_file(path, "app.py", SOURCE.replace("1", "10"), "fix: wrong size")
    fixed = SOURCE.replace("1", "10").replace("2", "20")
    commit_file(path, "app.py", fixed, "fix: load twice")
    commit_file(path, "app.py", fixed.replace("20", "2"), 'Revert "fix: load twice"')
    return path


def _scan(repo: Path) -> None:
    assert CliRunner().invoke(app, ["scan", str(repo)]).exit_code == 0


def _pin(repo: Path, target: str) -> None:
    CliRunner().invoke(app, ["pin", target, "Keep it", "--repo", str(repo)])


def _edit(repo: Path, old: str, new: str) -> None:
    path = repo / "app.py"
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def test_the_summary_comes_first(repo: Path) -> None:
    _scan(repo)

    for answer in (
        check_symbol_invariants("app.py", repo_path=str(repo)),
        check_diff_risk(repo_path=str(repo)),
        search_repo_scars("load", repo_path=str(repo)),
    ):
        assert next(iter(answer)) == "summary"


def test_a_symbol(repo: Path) -> None:
    _pin(repo, "app.py::Box.load")
    _scan(repo)
    today = datetime.now(UTC).date().isoformat()

    summary = check_symbol_invariants("app.py", "Box.load", repo_path=str(repo))["summary"]

    assert summary.startswith("app.py::Box.load: high risk. Broke 2 times, last on ")
    assert today[:7] in summary
    assert "1 revert, 1 bugfix. The code around it broke once. 1 pinned rule to keep." in summary


def test_a_symbol_without_scars_or_without_an_index(repo: Path) -> None:
    without_index = check_symbol_invariants("app.py", "free", repo_path=str(repo))["summary"]
    _scan(repo)
    without_scars = check_symbol_invariants("app.py", "free", repo_path=str(repo))["summary"]

    assert without_index == "app.py::free: Without an index, nobody knows what broke here."
    assert without_scars == "app.py::free: nothing broke here in the history that was scanned."


def test_a_change(repo: Path) -> None:
    assert check_diff_risk(repo_path=str(repo))["summary"] == "There are no changes to check."
    _edit(repo, "return 3", "return 4")
    assert "Without an index" in check_diff_risk(repo_path=str(repo))["summary"]

    _scan(repo)
    summary = check_diff_risk(repo_path=str(repo))["summary"]
    assert summary == "Your change touches nothing that broke before."

    _pin(repo, "app.py::Box.load")
    _edit(repo, "return 2", "return 5")
    summary = check_diff_risk(repo_path=str(repo))["summary"]
    assert summary.startswith("High risk: your change touches 2 places that broke before.")
    assert "The most fragile is app.py::Box.load. Broke 2 times" in summary
    assert "1 pinned rule to keep." in summary


def test_a_search(repo: Path) -> None:
    _pin(repo, "app.py::Box.load")
    _scan(repo)

    def summary(query: str) -> str:
        return search_repo_scars(query, repo_path=str(repo))["summary"]

    assert summary("twice") == "2 scars and 0 pinned rules found for 'twice'."
    assert summary("load") == "2 scars and 1 pinned rule found for 'load'."
    assert summary("giraffe").startswith("Nothing in the history or the pinned rules matches")
    assert summary(" ") == "Pass a word to search for."
