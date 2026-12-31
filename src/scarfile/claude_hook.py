"""Show Claude Code what broke in a function before it edits it.

Claude Code runs this before each Edit and Write. Context that such a hook adds only reaches Claude
together with the result of the edit, so this stops the first edit of a fragile place instead. Claude
reads why, and can make the same edit again.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from scarfile.checker import CheckResult, CheckWarning, check_repository
from scarfile.git_miner import GitMinerError, resolve_repo_root
from scarfile.mcp_answers import shorten, summarize_check
from scarfile.targets import path_in_repo

_SCARS_SHOWN = 5


class HookProblem(Exception):
    """Something the user should know. The edit goes on."""


def answer_hook(payload: str, *, seen_root: Path | None = None) -> dict[str, Any] | None:
    """Return the JSON that stops an edit, or None to let it through.

    `payload` is what Claude Code sends. `seen_root` is where the places Claude already knows about are
    kept, by default in the temporary directory.
    """
    event = json.loads(payload)
    tool_input = event.get("tool_input") or {}
    file = Path(tool_input.get("file_path") or "")
    if not file.is_absolute() or not file.is_file():
        return None  # A new file has no history.
    lines = _changed_lines(file, tool_input)
    if lines is None:
        return None
    try:
        repo_root = resolve_repo_root(file.parent)
    except GitMinerError:
        return None
    path = path_in_repo(str(file), repo_root)
    if path is None:
        return None

    seen = _Seen(seen_root or _default_seen_root(), event)
    result = check_repository(repo_root, diff_text=_as_diff(path, *lines))
    if not result.db_exists and seen.add(f"no index in {repo_root}"):
        raise HookProblem(f"There is no index yet. Run `scarfile scan` in {repo_root}.")

    serious = [warning for warning in result.warnings if _is_serious(warning, result)]
    new_places = [w for w in serious if seen.add(f"{repo_root} {path} {w.symbol_id} {w.rule_id}")]
    if not new_places:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": _explain(result),
        }
    }


def _is_serious(warning: CheckWarning, result: CheckResult) -> bool:
    """Return True for pinned rules, and for places where the risk is medium or high."""
    if warning.kind == "pinned_rule":
        return True
    return any(
        spot.symbol_id == warning.symbol_id and spot.risk != "low" for spot in result.spots
    )


def _explain(result: CheckResult) -> str:
    rules = [f"- Pinned rule: {w.message}" for w in result.warnings if w.kind == "pinned_rule"]
    scars = [
        f"- {w.commit_hash[:8]}, {w.authored_at[:10]}, {w.signal_type.replace('_', ' ')}: "
        f"{shorten(w.message)}"
        for w in result.warnings
        if w.kind == "invariant" and w.signal_type != "hotspot"
    ]
    lines = [f"Scarfile stopped this edit once. {summarize_check(result)}", *rules]
    lines += scars[:_SCARS_SHOWN]
    if len(scars) > _SCARS_SHOWN:
        lines.append(f"- and {len(scars) - _SCARS_SHOWN} more")
    lines.append(
        "If your edit is still right, make it again and it will go through. "
        "`git show <commit>` has the details."
    )
    return "\n".join(lines)


def _changed_lines(file: Path, tool_input: dict[str, Any]) -> list[tuple[int, int]] | None:
    """Return the first line and the number of lines of each part an edit changes."""
    try:
        source = _plain(file.read_bytes().decode("utf-8", errors="replace"))
    except OSError:
        return None
    if "content" in tool_input:
        return [_narrow(1, source, _plain(tool_input["content"]))]
    old = _plain(tool_input.get("old_string") or "")
    new = _plain(tool_input.get("new_string") or "")
    if not old:
        return None
    parts = []
    position = source.find(old)
    while position >= 0:
        parts.append(_narrow(source.count("\n", 0, position) + 1, old, new))
        if not tool_input.get("replace_all"):
            break
        position = source.find(old, position + len(old))
    return parts or None  # Without a match, the edit fails anyway.


def _plain(text: str) -> str:
    return text.replace("\r\n", "\n")


def _narrow(first_line: int, old: str, new: str) -> tuple[int, int]:
    """Leave out the lines at the start and the end that stay the same."""
    old_lines, new_lines = old.split("\n"), new.split("\n")
    shortest = min(len(old_lines), len(new_lines))
    start = 0
    while start < shortest and old_lines[start] == new_lines[start]:
        start += 1
    end = 0
    while end < shortest - start and old_lines[-1 - end] == new_lines[-1 - end]:
        end += 1
    count = len(old_lines) - start - end
    if count == 0:
        # Lines are only added. They belong to the code right before them.
        return first_line + max(0, start - 1), 1
    return first_line + start, count


def _as_diff(path: str, *parts: tuple[int, int]) -> str:
    """Write the lines as a diff that replaces each of them, for the file as it is now."""
    lines = [f"--- a/{path}\t", f"+++ b/{path}\t"]
    for start, count in sorted(set(parts)):
        lines.append(f"@@ -{start},{count} +{start},{count} @@")
        lines += ["-"] * count + ["+"] * count
    return "\n".join(lines) + "\n"


def _default_seen_root() -> Path:
    # /tmp is shared between users on Linux.
    user = os.getuid() if hasattr(os, "getuid") else "user"
    return Path(tempfile.gettempdir()) / f"scarfile-hook-{user}"


class _Seen:
    """Remember what was said in this session, so that nothing is said twice."""

    def __init__(self, root: Path, event: dict[str, Any]) -> None:
        # A subagent doesn't know what the main agent was told.
        session = f"{event.get('session_id', '')} {event.get('agent_id', '')}"
        self._directory = root / _digest(session)

    def add(self, what: str) -> bool:
        """Return True the first time, and False from then on."""
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            (self._directory / _digest(what)).touch(exist_ok=False)
        except OSError:
            # If it can't be remembered, the same edit would be stopped forever.
            return False
        return True


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:24]
