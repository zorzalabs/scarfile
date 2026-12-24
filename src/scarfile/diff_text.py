"""Split git diffs into files and read their names."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FileDiff:
    """The part of a diff that belongs to one file."""

    path: str
    lines: tuple[str, ...]
    is_deleted: bool


def split_lines(text: str) -> list[str]:
    """Split text into lines."""
    return text.splitlines()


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
    for line in section[1:]:
        if line.startswith("@@"):
            break
        if line.startswith("rename to "):
            path = _plain_name(line[len("rename to ") :])
        elif line.startswith("+++ "):
            new_path = header_path(line)
            is_deleted = new_path is None
            path = new_path or path
            break
    if not path:
        return None
    return FileDiff(path=path, lines=tuple(section), is_deleted=is_deleted)


def _path_from_git_line(line: str) -> str | None:
    """Read the name from `diff --git a/<name> b/<name>`, where the name may contain spaces."""
    names = line[len("diff --git ") :].rstrip("\r")
    middle = len(names) // 2
    old, new = _plain_name(names[:middle]), _plain_name(names[middle + 1 :])
    if old[2:] == new[2:]:
        return new[2:]
    _, found, renamed = names.rpartition(" b/")
    return renamed if found else None


def _plain_name(raw: str) -> str:
    """Undo what git adds around a name: quotes, and a tab after names with spaces."""
    name = raw.split("\t", 1)[0].rstrip("\r")
    if len(name) > 1 and name.startswith('"') and name.endswith('"'):
        return name[1:-1]
    return name
