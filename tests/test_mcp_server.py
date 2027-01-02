"""Integration tests for the read-only stdio MCP server and `scarfile mcp` CLI."""

from __future__ import annotations

import asyncio
import json
import queue
import subprocess
import sys
import threading
from importlib.metadata import version
from pathlib import Path
from typing import Any

from git_helpers import commit_file, git, init_repo
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import mcp
from scarfile.ranking import SEVERITY_RANK


def _scarfile_cmd() -> tuple[str, list[str]]:
    """Return command + args to invoke the `scarfile mcp` CLI entrypoint."""
    candidate = Path(sys.executable).with_name("scarfile")
    if candidate.is_file():
        return str(candidate), ["mcp"]
    return sys.executable, ["-m", "scarfile.cli", "mcp"]


def _parse_tool_payload(call_result: Any) -> dict[str, Any]:
    assert not call_result.is_error, f"MCP tool returned error: {call_result}"
    if call_result.structured_content is not None:
        return dict(call_result.structured_content)
    assert call_result.content, "Expected non-empty tool content"
    return json.loads(call_result.content[0].text)


def test_mcp_stdio_list_tools_and_every_tool_on_scanned_repo(tmp_path: Path) -> None:
    """End-to-end stdio MCP test covering tool listing and the tools on a scanned repo."""
    repo = init_repo(tmp_path / "scanned_mcp_repo")

    v1 = (
        "class AuthService:\n"
        "    def verify(self, token: str) -> bool:\n"
        "        return bool(token)\n\n"
        "    def logout(self, user_id: str) -> None:\n"
        "        pass\n"
    )
    commit_file(repo, "src/auth.py", v1, "feat: add AuthService")
    commit_file(
        repo,
        "src/utils.py",
        "def format_user(name: str) -> str:\n    return name.strip()\n",
        "feat: add format_user helper",
    )

    v2 = v1.replace(
        "return bool(token)",
        "return bool(token and token.strip())",
    )
    commit_file(repo, "src/auth.py", v2, "fix: reject whitespace bearer tokens (#101)")

    v3 = v2.replace(
        "return bool(token and token.strip())",
        "return bool(token and token.strip() and len(token) >= 8)",
    )
    commit_file(
        repo,
        "src/auth.py",
        v3,
        "Revert short-token acceptance causing auth regression (#102)",
    )

    v4 = v3.replace(
        "        pass",
        "        if not user_id:\n            return",
    )
    commit_file(repo, "src/auth.py", v4, "fix: guard empty user_id in logout (#103)")

    runner = CliRunner()
    scan_res = runner.invoke(app, ["scan", str(repo)])
    assert scan_res.exit_code == 0, scan_res.output

    pin_res = runner.invoke(
        app,
        [
            "pin",
            "src/auth.py::AuthService.verify",
            "Always reject expired or whitespace bearer tokens",
            "--repo",
            str(repo),
        ],
    )
    assert pin_res.exit_code == 0, pin_res.output

    # Generate a real working-tree diff touching AuthService.verify (fragile + pinned).
    edited_verify = v4.replace(
        "return bool(token and token.strip() and len(token) >= 8)",
        "return bool(token)",
    )
    (repo / "src/auth.py").write_text(edited_verify, encoding="utf-8")
    risky_diff = git(repo, "diff", "--no-color", "--unified=3", "src/auth.py")

    # Generate a clean diff touching an unscarred file/symbol.
    (repo / "src/utils.py").write_text(
        "def format_user(name: str) -> str:\n    return name.strip().lower()\n",
        encoding="utf-8",
    )
    clean_diff = git(repo, "diff", "--no-color", "--unified=3", "src/utils.py")

    cmd, args = _scarfile_cmd()

    async def _exercise_mcp() -> None:
        params = StdioServerParameters(command=cmd, args=args)
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()

            # 1. Verify tool listing, docstrings, and read-only annotations.
            tools_result = await session.list_tools()
            tools_by_name = {t.name: t for t in tools_result.tools}
            assert set(tools_by_name.keys()) == {
                "check_symbol_invariants",
                "check_diff_risk",
                "search_repo_scars",
                "top_fragile_symbols",
            }
            for tool in tools_by_name.values():
                assert tool.description and len(tool.description.strip()) > 20
                assert tool.annotations is not None
                assert tool.annotations.read_only_hint is True
                assert tool.annotations.destructive_hint is False

            # 2. check_symbol_invariants (file-level)
            file_inv = _parse_tool_payload(
                await session.call_tool(
                    "check_symbol_invariants",
                    {"file_path": "src/auth.py", "repo_path": str(repo)},
                )
            )
            assert file_inv["scanned"] is True
            assert file_inv["has_rules"] is True
            assert file_inv["auto_hint"] is None
            assert len(file_inv["pinned_rules"]) == 1
            assert "whitespace bearer tokens" in file_inv["pinned_rules"][0]["rule"]
            inv_summaries = [i["summary"] for i in file_inv["invariants"]]
            assert any("#101" in s for s in inv_summaries)
            assert any("#102" in s for s in inv_summaries)
            assert any("#103" in s for s in inv_summaries)

            # 3. check_symbol_invariants (symbol-filtered)
            sym_inv = _parse_tool_payload(
                await session.call_tool(
                    "check_symbol_invariants",
                    {
                        "file_path": "src/auth.py",
                        "symbol_name": "AuthService.verify",
                        "repo_path": str(repo),
                    },
                )
            )
            assert sym_inv["scanned"] is True
            assert len(sym_inv["pinned_rules"]) == 1
            sym_summaries = [i["summary"] for i in sym_inv["invariants"]]
            assert any("#101" in s for s in sym_summaries)
            assert any("#102" in s for s in sym_summaries)
            assert not any("#103" in s for s in sym_summaries)

            # 4. check_diff_risk on risky diff (must sort by severity & confidence)
            risk_res = _parse_tool_payload(
                await session.call_tool(
                    "check_diff_risk",
                    {"diff_text": risky_diff, "repo_path": str(repo)},
                )
            )
            assert risk_res["scanned"] is True
            assert risk_res["risk_level"] == "high"
            assert risk_res["warning_count"] == 4
            warnings = risk_res["warnings"]
            assert [w["severity"] for w in warnings] == ["critical", "high", "medium", "low"]
            assert warnings[0]["kind"] == "pinned_rule"
            sort_keys = [
                (SEVERITY_RANK[w["severity"]], float(w["confidence"]))
                for w in warnings
            ]
            assert sort_keys == sorted(sort_keys, reverse=True)
            assert any("#102" in w["message"] for w in warnings)
            assert any("#101" in w["message"] for w in warnings)
            assert "src/auth.py::AuthService.logout" not in {w["symbol_id"] for w in warnings}

            # 5. check_diff_risk on clean diff touching unrelated file/symbol
            clean_res = _parse_tool_payload(
                await session.call_tool(
                    "check_diff_risk",
                    {"diff_text": clean_diff, "repo_path": str(repo)},
                )
            )
            assert clean_res["risk_level"] == "none"
            assert clean_res["warning_count"] == 0

            # 6. search_repo_scars matches both FTS5 invariants and pinned rules
            search_res = _parse_tool_payload(
                await session.call_tool(
                    "search_repo_scars",
                    {"query": "whitespace bearer", "limit": 10, "repo_path": str(repo)},
                )
            )
            assert search_res["scanned"] is True
            assert search_res["auto_hint"] is None
            assert len(search_res["pinned_rules"]) == 1
            assert any("#101" in i["summary"] for i in search_res["invariants"])

            # 7. top_fragile_symbols lists the reverted function before the one with a bugfix.
            top_res = _parse_tool_payload(
                await session.call_tool("top_fragile_symbols", {"repo_path": str(repo)})
            )
            assert [place["symbol_id"] for place in top_res["places"]] == [
                "src/auth.py::AuthService.verify",
                "src/auth.py::AuthService.logout",
            ]

            limited_res = _parse_tool_payload(
                await session.call_tool(
                    "search_repo_scars",
                    {"query": "auth", "limit": 1, "repo_path": str(repo)},
                )
            )
            assert len(limited_res["pinned_rules"]) == 1
            assert limited_res["invariants"] == []
            assert limited_res["next_offset"] == 1

    asyncio.run(_exercise_mcp())


def test_mcp_graceful_handling_for_unscanned_repo_and_missing_scarfile_dir(
    tmp_path: Path,
) -> None:
    """All tools degrade gracefully on unscanned and rules-only repos."""
    unscanned_repo = init_repo(tmp_path / "unscanned_repo")
    commit_file(
        unscanned_repo,
        "src/app.py",
        "def run() -> int:\n    return 1\n",
        "feat: initial commit",
    )
    (unscanned_repo / "src/app.py").write_text(
        "def run() -> int:\n    return 2\n",
        encoding="utf-8",
    )
    sample_diff = git(unscanned_repo, "diff", "--no-color", "--unified=0")

    async def _run_checks() -> None:
        # 1. Unscanned git repo with NO `.scarfile/` directory at all.
        inv_res = _parse_tool_payload(
            await mcp.call_tool(
                "check_symbol_invariants",
                {"file_path": "src/app.py", "symbol_name": "run", "repo_path": str(unscanned_repo)},
            )
        )
        assert inv_res["scanned"] is False
        assert inv_res["has_rules"] is False
        assert inv_res["invariants"] == []
        assert inv_res["pinned_rules"] == []
        assert inv_res["auto_hint"] and "scarfile scan" in inv_res["auto_hint"]

        diff_res = _parse_tool_payload(
            await mcp.call_tool(
                "check_diff_risk",
                {"diff_text": sample_diff, "repo_path": str(unscanned_repo)},
            )
        )
        assert diff_res["scanned"] is False
        assert diff_res["risk_level"] == "none"
        assert diff_res["warnings"] == []
        assert diff_res["auto_hint"] and "scarfile scan" in diff_res["auto_hint"]

        search_res = _parse_tool_payload(
            await mcp.call_tool(
                "search_repo_scars",
                {"query": "run", "repo_path": str(unscanned_repo)},
            )
        )
        assert search_res["scanned"] is False
        assert search_res["invariants"] == []
        assert search_res["pinned_rules"] == []
        assert search_res["auto_hint"] and "scarfile scan" in search_res["auto_hint"]

        # Read-only guarantee: `.scarfile/` must NOT have been created.
        assert not (unscanned_repo / ".scarfile").exists()

        # 2. Rules-only repo (`.scarfile/rules.json` present, no `scarfile.db`).
        runner = CliRunner()
        pin_res = runner.invoke(
            app,
            [
                "pin",
                "src/app.py::run",
                "Keep run() deterministic",
                "--repo",
                str(unscanned_repo),
            ],
        )
        assert pin_res.exit_code == 0, pin_res.output

        rules_only_inv = _parse_tool_payload(
            await mcp.call_tool(
                "check_symbol_invariants",
                {"file_path": "src/app.py", "symbol_name": "run", "repo_path": str(unscanned_repo)},
            )
        )
        assert rules_only_inv["scanned"] is False
        assert rules_only_inv["has_rules"] is True
        assert len(rules_only_inv["pinned_rules"]) == 1
        assert rules_only_inv["auto_hint"] and "scarfile scan" in rules_only_inv["auto_hint"]

    asyncio.run(_run_checks())


def test_mcp_stdio_tells_clients_the_installed_version() -> None:
    cmd, args = _scarfile_cmd()

    async def _ask_for_version() -> str:
        params = StdioServerParameters(command=cmd, args=args)
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            return (await session.initialize()).server_info.version

    told = asyncio.run(_ask_for_version())

    assert told == version("scarfile")
    printed = CliRunner().invoke(app, ["--version"])
    assert printed.stdout.split() == ["scarfile", told]


def test_mcp_cli_stdout_hygiene_emits_only_valid_jsonrpc_frames() -> None:
    """Launching `scarfile mcp` must never emit Rich banners or non-JSON-RPC text to stdout."""
    cmd, args = _scarfile_cmd()
    proc = subprocess.Popen(
        [cmd, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None
    assert proc.stdout is not None
    assert proc.stderr is not None

    line_queue: queue.Queue[str | None] = queue.Queue()

    def _read_stdout() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                line_queue.put(line)
        finally:
            line_queue.put(None)

    reader = threading.Thread(target=_read_stdout, daemon=True)
    reader.start()

    stdout_lines: list[str] = []

    def _next_stdout_line(label: str, timeout: float = 10.0) -> str:
        try:
            line = line_queue.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError(
                f"Timed out waiting for {label} line from scarfile mcp stdout"
            ) from exc
        assert line is not None, (
            f"Unexpected EOF on stdout while waiting for {label} line"
        )
        stdout_lines.append(line)
        return line

    init_req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "pytest-hygiene", "version": "0.1.0"},
        },
    }
    initialized_notif = {
        "jsonrpc": "2.0",
        "method": "notifications/initialized",
    }
    list_tools_req = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/list",
        "params": {},
    }

    try:
        # 1. Write initialize request and flush stdin.
        proc.stdin.write(json.dumps(init_req) + "\n")
        proc.stdin.flush()

        # 2. Read initialize response line with timeout and assert valid JSON-RPC (id == 1).
        init_line = _next_stdout_line("initialize response")
        init_frame = json.loads(init_line)
        assert isinstance(init_frame, dict), f"Non-object JSON line on stdout: {init_line!r}"
        assert init_frame.get("jsonrpc") == "2.0", (
            f"Non-JSON-RPC frame on stdout: {init_line!r}"
        )
        assert init_frame.get("id") == 1, f"Expected id=1 in initialize response: {init_frame!r}"

        # 3. Write initialized notification and tools/list request, then flush stdin.
        proc.stdin.write(json.dumps(initialized_notif) + "\n")
        proc.stdin.write(json.dumps(list_tools_req) + "\n")
        proc.stdin.flush()

        # 4. Read tools/list response line and assert valid JSON-RPC (id == 2) with every tool.
        tools_line = _next_stdout_line("tools/list response")
        tools_frame = json.loads(tools_line)
        assert isinstance(tools_frame, dict), f"Non-object JSON line on stdout: {tools_line!r}"
        assert tools_frame.get("jsonrpc") == "2.0", (
            f"Non-JSON-RPC frame on stdout: {tools_line!r}"
        )
        assert tools_frame.get("id") == 2, f"Expected id=2 in tools/list response: {tools_frame!r}"
        returned_tool_names = {
            tool["name"] for tool in tools_frame["result"]["tools"]
        }
        assert returned_tool_names == {
            "check_symbol_invariants",
            "check_diff_risk",
            "search_repo_scars",
            "top_fragile_symbols",
        }

        # 5. Close stdin, wait for exit, and drain any remaining stdout.
        proc.stdin.close()
        proc.wait(timeout=10)
        reader.join(timeout=5)
        while True:
            try:
                remaining = line_queue.get_nowait()
            except queue.Empty:
                break
            if remaining is None:
                break
            stdout_lines.append(remaining)

        stderr_data = proc.stderr.read()
    finally:
        if not proc.stdin.closed:
            proc.stdin.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        reader.join(timeout=5)
        if not proc.stdout.closed:
            proc.stdout.close()
        if not proc.stderr.closed:
            proc.stderr.close()

    stdout_data = "".join(stdout_lines)
    assert proc.returncode == 0, f"scarfile mcp exited with {proc.returncode}; stderr={stderr_data}"
    assert "\x1b[" not in stdout_data, f"ANSI escape codes leaked to stdout: {stdout_data!r}"

    non_empty_lines = [line for line in stdout_data.splitlines() if line.strip()]
    assert len(non_empty_lines) >= 2, f"Expected JSON-RPC responses on stdout, got: {stdout_data!r}"
    for line in non_empty_lines:
        frame = json.loads(line)
        assert isinstance(frame, dict), f"Non-object JSON line on stdout: {line!r}"
        assert frame.get("jsonrpc") == "2.0", f"Non-JSON-RPC frame on stdout: {line!r}"
