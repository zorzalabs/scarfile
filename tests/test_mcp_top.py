"""`top_fragile_symbols` lists the same places as `scarfile top`."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import top_fragile_symbols

SOURCE = "def load():\n    return 1\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = init_repo(tmp_path / "repo")
    for file in ("src/a.py", "src2/b.py"):
        commit_file(path, file, SOURCE, "feat: add load")
        commit_file(path, file, SOURCE.replace("1", "2"), "fix: wrong number")
    commit_file(path, "src2/b.py", SOURCE, 'Revert "fix: wrong number"')
    CliRunner().invoke(app, ["scan", str(path)])
    return path


def test_the_most_fragile_place_comes_first(repo: Path) -> None:
    answer = top_fragile_symbols(repo_path=str(repo))

    first, second = answer["places"]
    assert first["symbol_id"] == "src2/b.py::load"
    assert (first["risk_level"], first["break_count"]) == ("high", 2)
    assert first["reason"] == "1 revert, 1 bugfix"
    assert second["symbol_id"] == "src/a.py::load"
    assert answer["summary"].startswith(
        "2 places in the repository broke before. The most fragile is src2/b.py::load, high risk."
    )


@pytest.mark.parametrize("path", ["src", "src/", "./src", "src/a.py", "{repo}/src"])
def test_a_path_limits_the_list(repo: Path, path: str) -> None:
    answer = top_fragile_symbols(path.format(repo=repo), repo_path=str(repo))

    assert [place["file_path"] for place in answer["places"]] == ["src/a.py"]


def test_the_repository_itself_is_a_path(repo: Path) -> None:
    assert top_fragile_symbols(str(repo), repo_path=str(repo))["total_count"] == 2


def test_nothing_broke(repo: Path) -> None:
    (repo / "docs").mkdir()

    summary = top_fragile_symbols("docs", repo_path=str(repo))["summary"]

    assert summary == "Nothing broke in docs in the history that was scanned."
