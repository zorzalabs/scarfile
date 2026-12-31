"""MCP answers stay short, and say how to get the rest."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

import pytest
from git_helpers import commit_file, commit_files, git, init_repo
from mcp.server.mcpserver.exceptions import ToolError
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_answers import MAX_ANSWER_LENGTH
from scarfile.mcp_server import mcp

FILES = [f"src/a/rather/long/directory/name/module_{number:02}.py" for number in range(20)]
SOURCE = "".join(f"def function_{number}(value):\n    return value + 0\n\n\n" for number in range(20))
CALLS: dict[str, dict[str, Any]] = {
    "check_symbol_invariants": {"file_path": FILES[0]},
    "check_diff_risk": {},
    "search_repo_scars": {"query": "number"},
    "top_fragile_symbols": {},
}


@pytest.fixture(scope="module")
def scanned_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A repository where every function of 20 files broke twice, and all of them are changed."""
    path = init_repo(tmp_path_factory.mktemp("size") / "repo")
    commit_files(path, dict.fromkeys(FILES, SOURCE), "feat: add modules")
    for step in (1, 2):
        content = SOURCE.replace("+ 0", f"+ {step}")
        title = f"fix: use the right number {'and explain why ' * 20}(step {step})"
        commit_files(path, dict.fromkeys(FILES, content), title)
    assert CliRunner().invoke(app, ["scan", str(path)]).exit_code == 0
    for file in FILES:
        (path / file).write_text(SOURCE.replace("+ 0", "+ 3"), encoding="utf-8")
    return path


@pytest.fixture
def repo(scanned_repo: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(scanned_repo, tmp_path / "repo"))


def _call(tool: str, repo: Path, **arguments: Any) -> tuple[dict[str, Any], int]:
    """Return the answer, and how many characters of text the client gets."""
    arguments = {**CALLS[tool], "repo_path": str(repo), **arguments}
    result: Any = asyncio.run(mcp.call_tool(tool, arguments))
    return result.structured_content, sum(len(part.text) for part in result.content)


def _entries(answer: dict[str, Any]) -> list[str]:
    lists = ("pinned_rules", "invariants", "warnings", "places")
    entries = [entry for name in lists for entry in answer.get(name, [])]
    return [f"{entry['symbol_id']} {entry.get('commit_hash') or entry.get('id')}" for entry in entries]


@pytest.mark.parametrize("tool", CALLS)
def test_a_default_answer_is_short(scanned_repo: Path, tool: str) -> None:
    answer, length = _call(tool, scanned_repo)

    assert length <= MAX_ANSWER_LENGTH
    assert len(_entries(answer)) >= 3
    assert f"call this again with offset {answer['next_offset']}" in answer["summary"]


@pytest.mark.parametrize("tool", CALLS)
def test_the_pages_have_every_entry_once(repo: Path, tool: str) -> None:
    CliRunner().invoke(app, ["pin", FILES[0], "Keep every number", "--repo", str(repo)])
    whole, _ = _call(tool, repo)
    total = whole.get("total_count", whole.get("warning_count"))
    seen: list[str] = []
    offset: int | None = 0

    while offset is not None:
        page, _ = _call(tool, repo, offset=offset, limit=100)
        seen += _entries(page)
        offset = page["next_offset"]

    assert len(seen) == len(set(seen)) == total > 20
    assert seen[: len(_entries(whole))] == _entries(whole)


@pytest.mark.parametrize("tool", CALLS)
def test_a_limit_is_kept_exactly(scanned_repo: Path, tool: str) -> None:
    assert len(_entries(_call(tool, scanned_repo, limit=2)[0])) == 2
    assert len(_entries(_call(tool, scanned_repo, limit=30)[0])) == 30
    with pytest.raises(ToolError, match="limit has to be"):
        _call(tool, scanned_repo, limit=0)


def test_an_offset_after_the_end_is_not_an_error(scanned_repo: Path) -> None:
    answer, _ = _call("search_repo_scars", scanned_repo, offset=100_000)

    assert _entries(answer) == []
    assert answer["next_offset"] is None


def test_a_pinned_rule_is_never_cut(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", "x = 1\n", "feat: add app")
    rule = "Keep this. " * 500
    CliRunner().invoke(app, ["pin", "app.py", rule, "--repo", str(repo)])

    answer, _ = _call("check_symbol_invariants", repo, file_path="app.py")

    assert answer["pinned_rules"][0]["rule"] == rule.strip()


def test_a_big_change_lists_the_files_with_warnings_first(repo: Path) -> None:
    git(repo, "checkout", "--", ".")
    for number in range(30):
        (repo / f"a{number}.txt").write_text("new\n", encoding="utf-8")
    (repo / FILES[5]).write_text(SOURCE, encoding="utf-8")
    git(repo, "add", "-A", "--", "*.txt")

    answer, length = _call("check_diff_risk", repo)

    assert length <= MAX_ANSWER_LENGTH
    assert answer["modified_file_count"] == 31
    assert answer["modified_files"][0]["file_path"] == FILES[5]
    assert answer["modified_files"][0]["touched_symbol_count"] == 20
    assert len(answer["modified_files"]) < 31
