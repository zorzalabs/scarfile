"""Every MCP tool reports a mistake the same way: as a tool error that says what to do."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from git_helpers import commit_file, init_repo
from mcp.server.mcpserver.exceptions import ToolError
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import check_symbol_invariants, mcp
from scarfile.store import DEFAULT_DB_RELATIVE_PATH

DIFF = "--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"

CALLS: dict[str, dict[str, Any]] = {
    "check_symbol_invariants": {"file_path": "app.py"},
    "check_diff_risk": {"diff_text": DIFF.format(path="app.py")},
    "search_repo_scars": {"query": "number"},
    "top_fragile_symbols": {},
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", "x = 1\n", "fix: wrong number")
    CliRunner().invoke(app, ["scan", str(path)])
    return path


def _error(tool: str, arguments: dict[str, Any]) -> str:
    with pytest.raises(ToolError) as caught:
        asyncio.run(mcp.call_tool(tool, arguments))
    return str(caught.value)


def test_every_tool_is_covered() -> None:
    assert {tool.name for tool in asyncio.run(mcp.list_tools())} == set(CALLS)


@pytest.mark.parametrize("tool", CALLS)
def test_a_directory_without_git_is_an_error(tmp_path: Path, tool: str) -> None:
    message = _error(tool, {**CALLS[tool], "repo_path": str(tmp_path)})

    assert "Not a git repository" in message
    assert "repo_path" in message


@pytest.mark.parametrize("tool", CALLS)
def test_a_broken_index_is_an_error(repo: Path, tool: str) -> None:
    index = repo / DEFAULT_DB_RELATIVE_PATH
    for path in index.parent.glob("scarfile.db*"):
        path.unlink()
    index.write_bytes(b"this is not a database" * 100)

    message = _error(tool, {**CALLS[tool], "repo_path": str(repo)})

    assert "Delete .scarfile/scarfile.db and run `scarfile scan`" in message


@pytest.mark.parametrize("path", ["../secret.py", "src/../../secret.py", "{outside}"])
def test_a_path_outside_of_the_repository_is_refused(repo: Path, tmp_path: Path, path: str) -> None:
    path = path.format(outside=tmp_path / "secret.py")

    message = _error("check_symbol_invariants", {"file_path": path, "repo_path": str(repo)})

    assert "outside of the repository" in message


def test_top_refuses_paths_that_are_outside_or_missing(repo: Path) -> None:
    assert "outside" in _error("top_fragile_symbols", {"path": "..", "repo_path": str(repo)})
    assert "no file or directory called lib" in _error(
        "top_fragile_symbols", {"path": "lib", "repo_path": str(repo)}
    )


def test_a_diff_with_a_path_outside_of_the_repository_is_refused(repo: Path) -> None:
    diff = DIFF.format(path="../secret.py")

    assert "outside" in _error("check_diff_risk", {"diff_text": diff, "repo_path": str(repo)})


@pytest.mark.parametrize("path", ["{repo}/app.py", "./app.py", "src/../app.py"])
def test_other_ways_to_write_a_path_work(repo: Path, path: str) -> None:
    answer = check_symbol_invariants(path.format(repo=repo), repo_path=str(repo))

    assert answer["file_path"] == "app.py"
    assert len(answer["invariants"]) == 1
