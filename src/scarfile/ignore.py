"""Gitignore-style patterns for files that `scarfile scan` should leave out."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

IGNORE_RELATIVE_PATH = Path(".scarfile") / "ignore"


@dataclass(frozen=True)
class _Pattern:
    regex: re.Pattern[str]
    negated: bool
    directories_only: bool


def _translate_segment(segment: str) -> str | None:
    """Translate one part of a pattern, without slashes, to a regular expression."""
    parts: list[str] = []
    index = 0
    while index < len(segment):
        char = segment[index]
        index += 1
        if char == "*":
            parts.append("[^/]*")
        elif char == "?":
            parts.append("[^/]")
        elif char == "\\":
            if index == len(segment):
                return None
            parts.append(re.escape(segment[index]))
            index += 1
        elif char == "[":
            # A "]" right after the opening bracket belongs to the set.
            start = index + 1 if segment[index : index + 1] in ("!", "^") else index
            end = segment.find("]", start + 1)
            if end == -1:
                return None
            members = re.sub(r"([\[&~|^])", r"\\\1", segment[start:end])
            if members.startswith("]"):
                members = "\\" + members
            parts.append(f"(?!/)[{'^' if start > index else ''}{members}]")
            index = end + 1
        else:
            parts.append(re.escape(char))
    return "".join(parts)


def _parse_line(line: str) -> _Pattern | None:
    text = line.rstrip("\r\n")
    # Trailing spaces don't count, unless the last one is escaped.
    while text.endswith(" ") and not text.endswith("\\ "):
        text = text[:-1]
    if not text or text.startswith("#"):
        return None
    negated = text.startswith("!")
    if negated:
        text = text[1:]
    directories_only = text.endswith("/")
    text = text.removesuffix("/")
    anchored = "/" in text
    segments = text.removeprefix("/").split("/")
    if segments == [""]:
        return None

    regex = "" if anchored else "(?:.*/)?"
    for position, segment in enumerate(segments):
        is_last = position == len(segments) - 1
        if segment == "**":
            regex += ".+" if is_last else "(?:.*/)?"
            continue
        translated = _translate_segment(segment)
        if translated is None:
            return None
        regex += translated if is_last else f"{translated}/"
    try:
        return _Pattern(re.compile(regex, re.DOTALL), negated, directories_only)
    except re.error:
        return None


class IgnoreRules:
    """Ordered ignore patterns. As in git, the last pattern that matches decides."""

    def __init__(self, lines: Iterable[str] = ()) -> None:
        self._patterns = [
            pattern for line in lines if (pattern := _parse_line(line)) is not None
        ]

    @classmethod
    def load(cls, repo_root: Path, extra_lines: Iterable[str] = ()) -> IgnoreRules:
        """Read `.scarfile/ignore`, if there is one, and add `extra_lines` after it."""
        path = repo_root / IGNORE_RELATIVE_PATH
        text = path.read_text(encoding="utf-8-sig", errors="replace") if path.is_file() else ""
        return cls([*text.split("\n"), *extra_lines])

    def decide(self, file_path: str) -> bool | None:
        """Return True to ignore a file, False if a `!` pattern keeps it, None if none match."""
        parts = file_path.split("/")
        decision: bool | None = None
        for depth in range(1, len(parts) + 1):
            match = self._last_match("/".join(parts[:depth]), is_directory=depth < len(parts))
            if match is None:
                continue
            decision = not match.negated
            if decision:
                # Git can't bring back a file once its directory is ignored.
                return True
        return decision

    def _last_match(self, path: str, *, is_directory: bool) -> _Pattern | None:
        for pattern in reversed(self._patterns):
            if pattern.directories_only and not is_directory:
                continue
            if pattern.regex.fullmatch(path):
                return pattern
        return None
