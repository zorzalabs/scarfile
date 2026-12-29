"""Split git diffs into files and read their names."""

from __future__ import annotations

import re
from dataclasses import dataclass

_ESCAPE_RE = re.compile(rb"\\([0-7]{3}|.)")
_ESCAPED_CHARS = {b"a": b"\a", b"b": b"\b", b"f": b"\f", b"n": b"\n", b"r": b"\r", b"t": b"\t", b"v": b"\v"}


@dataclass(frozen=True)
class FileDiff:
    """The part of a diff that belongs to one file."""

    path: str
    lines: tuple[str, ...]
    is_deleted: bool
    # Only set if the diff renames the file.
    old_path: str | None = None


def split_lines(text: str) -> list[str]:
    """Split text the way git counts lines: at `\\n` only.

    `str.splitlines` also splits at form feeds, `\\u2028` and others, which shifts line numbers.
    """
    return text.split("\n")


def header_path(line: str) -> str | None:
    """Return the name in a `--- ` or `+++ ` line, or None for `/dev/null`."""
    name = _plain_name(line[4:])
    if name == "/dev/null":
        return None
    return name[2:] if name.startswith(("a/", "b/")) else name


def split_files(diff_text: str) -> list[FileDiff]:
    """Split the output of `git diff` or `git show` at its `diff --git` lines."""
    sections: list[list[str]] = []
    for line in split_lines(diff_text):
        if line.startswith("diff --git "):
            sections.append([line])
        elif sections:
            sections[-1].append(line)
    return [file_diff for section in sections if (file_diff := _read_section(section))]


def _read_section(section: list[str]) -> FileDiff | None:
    path = _path_from_git_line(section[0])
    is_deleted = False
    old_path = None
    for line in section[1:]:
        if line.startswith("@@"):
            break
        if line.startswith("rename from "):
            old_path = _plain_name(line[len("rename from ") :])
        elif line.startswith("rename to "):
            path = _plain_name(line[len("rename to ") :])
        elif line.startswith("+++ "):
            is_deleted = _plain_name(line[4:]) == "/dev/null"
            if path is None:
                path = header_path(line)
            break
    if not path:
        return None
    return FileDiff(path=path, lines=tuple(section), is_deleted=is_deleted, old_path=old_path)


def _path_from_git_line(line: str) -> str | None:
    """Read the name from `diff --git a/<name> b/<name>`, where the name may contain spaces.

    The prefixes depend on the user's git settings: `a/` and `b/`, others such as `i/` and
    `w/`, or none. Without prefixes both names are the same.
    """
    names = line[len("diff --git ") :].rstrip("\r")
    middle = len(names) // 2
    old, new = _plain_name(names[:middle]), _plain_name(names[middle + 1 :])
    if old == new:
        return new
    if old[1:] == new[1:] and new[1:2] == "/":
        return new[2:]
    _, found, renamed = names.rpartition(" b/")
    return renamed if found else None


def _plain_name(raw: str) -> str:
    """Undo what git adds around a name: quotes, and a tab after names with spaces."""
    name = raw.split("\t", 1)[0].rstrip("\r")
    if len(name) > 1 and name.startswith('"') and name.endswith('"'):
        return _unquote(name[1:-1])
    return name


def _unquote(quoted: str) -> str:
    """Decode the escapes git uses in quoted names: `\\"`, `\\t`, or bytes such as `\\303`."""

    def decode(match: re.Match[bytes]) -> bytes:
        code = match.group(1)
        if len(code) == 3:
            return bytes([int(code, 8) & 0xFF])
        return _ESCAPED_CHARS.get(code, code)

    return _ESCAPE_RE.sub(decode, quoted.encode("utf-8")).decode("utf-8", errors="replace")
