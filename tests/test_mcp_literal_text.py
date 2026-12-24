"""MCP answers contain rule text and commit titles exactly as they were written."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import (
    check_diff_risk,
    check_symbol_invariants,
    search_repo_scars,
)


@pytest.fixture(params=["[str]", "[/api]", ":bug:"])
def text(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def repo(tmp_path: Path, text: str) -> Path:
    """A scanned repository whose only fix and only rule contain `text`."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", "x = 1\n", "feat: add app")
    commit_file(path, "app.py", "x = 2\n", f"fix: crash in {text} parser")
    assert CliRunner().invoke(app, ["scan", str(path)]).exit_code == 0
    pinned = CliRunner().invoke(app, ["pin", "app.py", f"Return {text} parser", "--repo", str(path)])
    assert pinned.exit_code == 0
    return path


def test_check_symbol_invariants(repo: Path, text: str) -> None:
    answer = check_symbol_invariants("app.py", repo_path=str(repo))

    assert [r["rule"] for r in answer["pinned_rules"]] == [f"Return {text} parser"]
    assert [i["summary"] for i in answer["invariants"]] == [f"fix: crash in {text} parser"]


def test_check_diff_risk(repo: Path, text: str) -> None:
    (repo / "app.py").write_text("x = 3\n", encoding="utf-8")

    answer = check_diff_risk(git(repo, "diff") + "\n", repo_path=str(repo))

    assert [w["message"] for w in answer["warnings"]] == [
        f"Return {text} parser",
        f"fix: crash in {text} parser",
    ]


def test_search_repo_scars(repo: Path, text: str) -> None:
    answer = search_repo_scars("parser", repo_path=str(repo))

    assert [r["rule"] for r in answer["pinned_rules"]] == [f"Return {text} parser"]
    assert [i["summary"] for i in answer["invariants"]] == [f"fix: crash in {text} parser"]
