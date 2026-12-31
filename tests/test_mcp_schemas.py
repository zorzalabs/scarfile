"""Every MCP tool publishes the exact shape of its answer."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from git_helpers import commit_file, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import mcp

LISTS = {
    "check_symbol_invariants": ["pinned_rules", "invariants"],
    "check_diff_risk": ["warnings", "modified_files"],
    "search_repo_scars": ["pinned_rules", "invariants"],
    "top_fragile_symbols": ["places"],
}
ARGUMENTS = {"check_symbol_invariants": {"file_path": "app.py"}, "search_repo_scars": {"query": "number"}}


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = init_repo(tmp_path_factory.mktemp("schemas") / "repo")
    commit_file(path, "app.py", "x = 1\n", "fix: wrong number")
    CliRunner().invoke(app, ["pin", "app.py", "Keep the number", "--repo", str(path)])
    CliRunner().invoke(app, ["scan", str(path)])
    (path / "app.py").write_text("x = 2\n", encoding="utf-8")
    return path


def _schemas() -> dict[str, dict[str, Any]]:
    return {tool.name: tool.output_schema or {} for tool in asyncio.run(mcp.list_tools())}


def test_every_tool_is_covered() -> None:
    assert set(_schemas()) == set(LISTS)


@pytest.mark.parametrize("tool", LISTS)
def test_the_answer_has_the_fields_of_the_schema(repo: Path, tool: str) -> None:
    schema = _schemas()[tool]

    arguments = {**ARGUMENTS.get(tool, {}), "repo_path": str(repo)}
    result: Any = asyncio.run(mcp.call_tool(tool, arguments))
    answer = result.structured_content

    assert set(answer) == set(schema["properties"]) == set(schema["required"])
    assert "summary" in answer
    for name in LISTS[tool]:
        entry_schema = schema["$defs"][schema["properties"][name]["items"]["$ref"].split("/")[-1]]
        assert answer[name], name
        for entry in answer[name]:
            assert set(entry) == set(entry_schema["properties"])
    # Clients that only read text get the same, with the summary at the top.
    text = result.content[0].text
    assert json.loads(text) == answer
    assert next(iter(json.loads(text))) == "summary"
