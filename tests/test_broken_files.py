"""Commands that read a broken file in `.scarfile/`."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo
from mcp.server.mcpserver.exceptions import ToolError
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import (
    check_diff_risk,
    check_symbol_invariants,
    search_repo_scars,
)
from scarfile.store import DEFAULT_DB_RELATIVE_PATH, DEFAULT_RULES_RELATIVE_PATH

CONFLICT = "[\n<<<<<<< HEAD\n  {}\n=======\n>>>>>>> branch\n]\n"

COMMANDS = {
    "rules": ["rules"],
    "pin": ["pin", "app.py", "Keep x small"],
    "unpin": ["unpin", "first"],
    "explain": ["explain", "app.py"],
    "check": ["check"],
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", "x = 1\n", "feat: add app")
    (path / "app.py").write_text("x = 2\n", encoding="utf-8")
    return path


def _break_rules(repo: Path, content: bytes) -> Path:
    rules_path = repo / DEFAULT_RULES_RELATIVE_PATH
    rules_path.parent.mkdir(exist_ok=True)
    rules_path.write_bytes(content)
    return rules_path


@pytest.mark.parametrize("args", COMMANDS.values(), ids=COMMANDS)
def test_every_command_names_a_merge_conflict_in_the_rules(repo: Path, args: list[str]) -> None:
    rules_path = _break_rules(repo, CONFLICT.encode())

    result = CliRunner().invoke(app, [*args, "--repo", str(repo)])

    assert result.exit_code == 1, result.output
    assert "rules.json has an unresolved merge conflict" in result.stderr
    assert rules_path.read_bytes() == CONFLICT.encode()


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"[{]", "not valid JSON"),
        (b"{}", "has to contain a JSON list"),
        (b'["\xff"]', "not valid UTF-8"),
    ],
)
def test_other_broken_rules_are_named_too(repo: Path, content: bytes, reason: str) -> None:
    _break_rules(repo, content)

    result = CliRunner().invoke(app, ["rules", "--repo", str(repo)])

    assert result.exit_code == 1, result.output
    assert reason in result.stderr


@pytest.mark.parametrize("command", ["scan", "check", "explain", "status", "top"])
def test_every_command_names_a_damaged_index(repo: Path, command: str) -> None:
    index = repo / DEFAULT_DB_RELATIVE_PATH
    index.parent.mkdir()
    index.write_bytes(b"this is not a database" * 100)
    target = {"scan": [str(repo)], "explain": ["app.py", "--repo", str(repo)]}

    result = CliRunner().invoke(app, [command, *target.get(command, ["--repo", str(repo)])])

    assert result.exit_code == 1, result.output
    assert "The index is damaged" in result.stderr
    assert "Delete .scarfile/scarfile.db" in result.stderr


def test_mcp_tools_name_the_broken_file(repo: Path) -> None:
    _break_rules(repo, CONFLICT.encode())

    for ask in (
        lambda: check_symbol_invariants("app.py", repo_path=str(repo)),
        lambda: check_diff_risk("", repo_path=str(repo)),
        lambda: search_repo_scars("app", repo_path=str(repo)),
    ):
        with pytest.raises(ToolError, match="rules.json"):
            ask()
