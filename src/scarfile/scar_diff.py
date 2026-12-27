"""Find the part of a commit that belongs to one scar."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from scarfile.ast_anchor import (
    extract_symbols,
    map_line_ranges_to_symbols,
    parse_diff_hunks,
)
from scarfile.diff_text import split_lines
from scarfile.git_miner import get_commit_file_diffs, get_file_at_commit

CONTEXT_LINES = 3


def scar_diff(
    repo_root: Path, commit_hash: str, symbol_id: str, file_path: str, old_paths: Collection[str] = ()
) -> list[str]:
    """Return the diff lines of a commit that touch a symbol, or a whole file if `symbol_id` is empty.

    `file_path` is the path the file has now, and `old_paths` are the ones it may have had back then.
    """
    diffs = get_commit_file_diffs(repo_root, commit_hash, context_lines=CONTEXT_LINES)
    path = next((path for path in (file_path, *old_paths) if path in diffs), None)
    if path is None:
        return []
    hunks = _split_hunks(diffs[path])
    if symbol_id:
        source = get_file_at_commit(repo_root, commit_hash, path) or ""
        symbols = extract_symbols(source, file_path)
        hunks = [
            hunk
            for hunk in hunks
            if symbol_id
            in {
                symbol.symbol_id
                for symbol in map_line_ranges_to_symbols(
                    symbols, parse_diff_hunks("\n".join(hunk)), source=source
                )
            }
        ]
    return [line for hunk in hunks for line in hunk]


def _split_hunks(file_diff: str) -> list[list[str]]:
    hunks: list[list[str]] = []
    for line in split_lines(file_diff.rstrip("\n")):
        if line.startswith("@@"):
            hunks.append([])
        if hunks:
            hunks[-1].append(line.rstrip("\r"))
    return hunks
