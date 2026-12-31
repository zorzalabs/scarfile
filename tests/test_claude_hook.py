"""The hook that shows Claude Code what broke before it edits a function."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.claude_hook import answer_hook
from scarfile.cli import app

SOURCE = """\
def load():
    first = 1
    return first


def save():
    return 2


def free():
    return 3
"""
FILE = "src/größe a.py"


@pytest.fixture(scope="module")
def scanned_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A repository with a revert in `load`, one bugfix in `save` and a rule for `free`."""
    path = init_repo(tmp_path_factory.mktemp("hook") / "repo")
    commit_file(path, FILE, SOURCE, "feat: add functions")
    commit_file(path, FILE, SOURCE.replace("1", "10"), "perf: load faster")
    commit_file(path, FILE, SOURCE, 'Revert "perf: load faster"')
    commit_file(path, FILE, SOURCE.replace("2", "20"), "fix: save the right number")
    CliRunner().invoke(app, ["pin", f"{FILE}::free", "Keep it free", "--repo", str(path)])
    assert CliRunner().invoke(app, ["scan", str(path)]).exit_code == 0
    return path


@pytest.fixture
def repo(scanned_repo: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(scanned_repo, tmp_path / "repo"))


@pytest.fixture(autouse=True)
def seen_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("scarfile.claude_hook._default_seen_root", lambda: tmp_path / "seen")
    return tmp_path / "seen"


def _event(path: Path, tool_input: dict[str, Any], **event: Any) -> str:
    name = "Write" if "content" in tool_input else "Edit"
    return json.dumps(
        {
            "session_id": "one",
            "hook_event_name": "PreToolUse",
            "tool_name": name,
            "tool_input": {"file_path": str(path), **tool_input},
            **event,
        }
    )


def _edit(repo: Path, old: str, new: str, **event: Any) -> str | None:
    """Return why the edit was stopped, or None if it went through."""
    answer = answer_hook(_event(repo / FILE, {"old_string": old, "new_string": new}, **event))
    if answer is None:
        return None
    output = answer["hookSpecificOutput"]
    assert (output["hookEventName"], output["permissionDecision"]) == ("PreToolUse", "deny")
    return output["permissionDecisionReason"]


def test_the_first_edit_of_a_fragile_function_is_stopped_with_the_reason(repo: Path) -> None:
    reason = _edit(repo, "first = 1", "first = 10")

    assert reason is not None
    assert "High risk" in reason
    assert f"{FILE}::load" in reason
    assert 'revert: Revert "perf: load faster"' in reason
    assert "make it again and it will go through" in reason
    assert "save the right number" not in reason


def test_the_second_try_goes_through_until_another_session(repo: Path) -> None:
    assert _edit(repo, "first = 1", "first = 10")

    assert _edit(repo, "first = 1", "first = 10") is None
    assert _edit(repo, "return first", "return 1") is None
    assert _edit(repo, "first = 1", "first = 10", session_id="two")
    assert _edit(repo, "first = 1", "first = 10", agent_id="helper")


def test_a_pinned_rule_stops_the_edit_too(repo: Path) -> None:
    reason = _edit(repo, "return 3", "return 4")

    assert reason is not None
    assert "- Pinned rule: Keep it free" in reason


def test_a_place_with_low_risk_does_not_stop_the_edit(repo: Path) -> None:
    assert _edit(repo, "return 20", "return 21") is None


def test_lines_that_stay_the_same_do_not_count(repo: Path) -> None:
    old = "    return first\n\n\ndef save():\n    return 20"

    assert _edit(repo, old, old.replace("20", "21")) is None


def test_replace_all_looks_at_every_match(repo: Path) -> None:
    def edit(*, replace_all: bool) -> dict[str, Any] | None:
        words = {"old_string": "return ", "new_string": "return  ", "replace_all": replace_all}
        return answer_hook(_event(repo / FILE, words))

    git(repo, "rm", "-q", "--cached", FILE)
    text = (repo / FILE).read_text(encoding="utf-8")
    # Now the first match is in a function without history.
    (repo / FILE).write_text(f"def new():\n    return 0\n\n\n{text}", encoding="utf-8")

    assert edit(replace_all=False) is None
    assert edit(replace_all=True) is not None


def test_write_only_counts_the_lines_that_change(repo: Path) -> None:
    text = (repo / FILE).read_text(encoding="utf-8")

    def write(content: str) -> dict[str, Any] | None:
        return answer_hook(_event(repo / FILE, {"content": content}))

    assert write(text.replace("return 20", "return 21")) is None
    assert write(text.replace("first = 1", "first = 10")) is not None


def test_windows_line_breaks(repo: Path) -> None:
    text = (repo / FILE).read_text(encoding="utf-8")
    (repo / FILE).write_bytes(text.replace("\n", "\r\n").encode())

    assert _edit(repo, "    first = 1\n    return first", "    return 1")


@pytest.mark.parametrize("name", ["new.py", "src/new/deep.py"])
def test_a_new_file_goes_through(repo: Path, name: str) -> None:
    assert answer_hook(_event(repo / name, {"content": "x = 1\n"})) is None


def test_a_file_outside_of_git_goes_through(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("one\n", encoding="utf-8")

    assert answer_hook(_event(tmp_path / "notes.txt", {"content": "two\n"})) is None


def test_an_edit_is_never_stopped_if_that_cannot_be_remembered(repo: Path, seen_root: Path) -> None:
    seen_root.write_text("not a directory", encoding="utf-8")

    assert _edit(repo, "first = 1", "first = 10") is None


def _run(event: str) -> Any:
    return CliRunner().invoke(app, ["claude-hook"], input=event)


def test_the_command_prints_json_only(repo: Path) -> None:
    event = _event(repo / FILE, {"old_string": "first = 1", "new_string": "first = 10"})

    stopped, passed = _run(event), _run(event)

    assert json.loads(stopped.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert (stopped.exit_code, passed.exit_code, passed.output) == (0, 0, "")


def test_problems_are_told_to_the_user_without_stopping_the_edit(repo: Path) -> None:
    """Claude Code goes on with exit code 1, and would block with 2."""
    event = _event(repo / FILE, {"old_string": "first = 1", "new_string": "first = 10"})
    shutil.rmtree(repo / ".scarfile")

    missing, again, nonsense = _run(event), _run(event), _run("not json")

    assert (missing.exit_code, missing.stdout) == (1, "")
    assert "scarfile scan" in missing.stderr
    assert (again.exit_code, again.output) == (0, "")
    assert (nonsense.exit_code, nonsense.stdout) == (1, "")
