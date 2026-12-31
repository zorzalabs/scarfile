"""MCP answers say when the index is missing or old, and which command to run."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from git_helpers import commit_file, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import (
    check_diff_risk,
    check_symbol_invariants,
    search_repo_scars,
    top_fragile_symbols,
)

ASK: dict[str, Callable[[str], dict[str, Any]]] = {
    "check_symbol_invariants": lambda repo: check_symbol_invariants("app.py", repo_path=repo),
    "check_diff_risk": lambda repo: check_diff_risk(repo_path=repo),
    "search_repo_scars": lambda repo: search_repo_scars("number", repo_path=repo),
    "top_fragile_symbols": lambda repo: top_fragile_symbols(repo_path=repo),
}


@pytest.fixture(params=["repo", "my repo"])
def repo(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    path = init_repo(tmp_path / request.param)
    commit_file(path, "app.py", "x = 1\n", "fix: wrong number")
    return path


@pytest.mark.parametrize("ask", ASK.values(), ids=ASK)
def test_the_hint_names_the_command_for_this_repository(
    repo: Path, ask: Callable[[str], dict[str, Any]]
) -> None:
    path = f'"{repo.resolve()}"' if " " in str(repo) else str(repo.resolve())
    command = f"`scarfile scan {path}`"

    assert ask(str(repo))["auto_hint"].startswith("There is no index yet")
    assert command in ask(str(repo))["auto_hint"]

    CliRunner().invoke(app, ["scan", str(repo)])
    assert ask(str(repo))["auto_hint"] is None

    commit_file(repo, "app.py", "x = 2\n", "fix: wrong number again")
    assert "1 commit behind" in ask(str(repo))["auto_hint"]
    assert command in ask(str(repo))["auto_hint"]
