"""An agent sees what broke before it edits, with the real `scarfile` processes."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from git_helpers import commit_file, init_repo
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

SOURCE = """\
def refresh(session):
    with lock:
        return session.rotate()


def show(session):
    return str(session)
"""
UNLOCKED = SOURCE.replace("    with lock:\n        return", "    return")
SCARFILE = [sys.executable, "-c", "from scarfile.cli import main; main()"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A scanned repository where removing the lock was reverted once."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "auth.py", SOURCE, "feat: add sessions")
    commit_file(path, "auth.py", UNLOCKED, "perf: refresh without the lock")
    commit_file(path, "auth.py", SOURCE, 'Revert "perf: refresh without the lock"')
    subprocess.run([*SCARFILE, "scan", str(path)], check=True, capture_output=True)
    return path


@asynccontextmanager
async def _server(repo: Path) -> AsyncIterator[ClientSession]:
    # Clients start the server in the repository, so no tool needs `repo_path`.
    params = StdioServerParameters(command=SCARFILE[0], args=[*SCARFILE[1:], "mcp"], cwd=repo)
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        yield session


async def _ask(session: ClientSession, tool: str, **arguments: Any) -> str:
    """Return the text of an answer, which is what the model reads."""
    result: Any = await session.call_tool(tool, arguments)
    assert not result.is_error, result
    return result.content[0].text


def test_an_agent_that_uses_the_tools(repo: Path) -> None:
    async def work() -> None:
        async with _server(repo) as session:
            top = await _ask(session, "top_fragile_symbols")
            assert "The most fragile is auth.py::refresh, high risk." in top

            before = await _ask(session, "check_symbol_invariants", file_path="auth.py::refresh")
            assert "high risk. Broke once" in before
            assert "refresh without the lock" in before

            past = await _ask(session, "search_repo_scars", query="lock")
            assert "1 scar and 0 pinned rules found" in past

            assert "no changes to check" in await _ask(session, "check_diff_risk")
            (repo / "auth.py").write_text(UNLOCKED, encoding="utf-8")
            after = await _ask(session, "check_diff_risk")
            assert "High risk: your change touches 1 place that broke before." in after

    asyncio.run(work())


def test_a_mistake_reaches_the_agent_as_an_error_it_can_act_on(repo: Path) -> None:
    async def work() -> None:
        async with _server(repo) as session:
            result: Any = await session.call_tool("check_symbol_invariants", {"file_path": "auht.py"})
            assert result.is_error
            assert "Did you mean auth.py?" in result.content[0].text

            assert "refresh" in await _ask(session, "check_symbol_invariants", file_path="auth.py")

    asyncio.run(work())


def test_the_hook_warns_an_agent_that_never_asked(repo: Path, tmp_path: Path) -> None:
    """The agent only edits. The hook has to stop it before the file changes."""
    file = repo / "auth.py"
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    env = {**os.environ, **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(temporary))}
    seen_by_agent: list[str] = []

    def edit(old: str, new: str) -> bool:
        """Do what Claude Code does: ask the hook, and only then change the file."""
        event = {
            "session_id": "session",
            "cwd": str(repo),
            "hook_event_name": "PreToolUse",
            "tool_name": "Edit",
            "tool_input": {"file_path": str(file), "old_string": old, "new_string": new},
        }
        hook = subprocess.run(
            [*SCARFILE, "claude-hook"],
            input=json.dumps(event).encode(),
            capture_output=True,
            check=False,
            env=env,
        )
        assert (hook.returncode, hook.stderr) == (0, b"")
        if hook.stdout:
            output = json.loads(hook.stdout)["hookSpecificOutput"]
            seen_by_agent.append(output["permissionDecisionReason"])
            return output["permissionDecision"] != "deny"
        file.write_text(file.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        return True

    assert edit("return str(session)", "return repr(session)")
    assert not seen_by_agent

    risky = ("    with lock:\n        return", "    return")
    assert not edit(*risky)
    assert "with lock:" in file.read_text(encoding="utf-8")
    assert "refresh without the lock" in seen_by_agent[0]

    # A change that keeps the lock goes through, without a second warning.
    assert edit("return session.rotate()", "return session.rotate(force=True)")
    assert len(seen_by_agent) == 1
