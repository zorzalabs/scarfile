"""Tree-sitter AST symbol extraction and git diff hunk anchoring."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from scarfile.broken_source import trusted_symbols
from scarfile.diff_text import split_files, split_lines
from scarfile.languages import language_for_file, parser_for
from scarfile.symbols import SymbolInfo, separate_repeated_names

_HUNK_HEADER_RE = re.compile(
    r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@"
)


@dataclass(frozen=True)
class DiffHunkRange:
    """1-indexed inclusive line range modified in the target (new) file."""

    start_line: int
    end_line: int


def _normalize_path(file_path: str) -> str:
    normalized = file_path.replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def extract_symbols(source: str, file_path: str) -> list[SymbolInfo]:
    """Extract top-level and nested symbols from source code using Tree-sitter.

    Returns an empty list for unsupported file extensions and empty sources (allowing callers to
    fall back to file-level anchoring). A file with syntax errors keeps the symbols that are still clear.
    """
    norm_path = _normalize_path(file_path)
    language = language_for_file(norm_path)
    if language is None or not source or not source.strip():
        return []

    tree = parser_for(language).parse(source.encode("utf-8", errors="replace"))
    root = tree.root_node
    symbols = language.collect_symbols(root, norm_path)
    if root.has_error:
        symbols = trusted_symbols(symbols, root, split_lines(source))
    return separate_repeated_names(symbols)


def is_every_symbol_known(source: str, file_path: str) -> bool:
    """Return False if `extract_symbols` may miss some: no grammar for the file, or a syntax error."""
    language = language_for_file(_normalize_path(file_path))
    if language is None:
        return False
    tree = parser_for(language).parse(source.encode("utf-8", errors="replace"))
    return not tree.root_node.has_error


def _merge_line_numbers(lines: Sequence[int]) -> list[DiffHunkRange]:
    if not lines:
        return []
    ordered = sorted({ln for ln in lines if ln >= 1})
    if not ordered:
        return []
    merged: list[DiffHunkRange] = []
    start = ordered[0]
    end = ordered[0]
    for ln in ordered[1:]:
        if ln <= end + 1:
            end = ln
        else:
            merged.append(DiffHunkRange(start_line=start, end_line=end))
            start = ln
            end = ln
    merged.append(DiffHunkRange(start_line=start, end_line=end))
    return merged


def _merge_ranges(ranges: Sequence[DiffHunkRange]) -> list[DiffHunkRange]:
    return _merge_line_numbers([ln for r in ranges for ln in range(r.start_line, r.end_line + 1)])


def parse_diff_hunks(diff_text: str) -> list[DiffHunkRange]:
    """Parse unified diff text for a single file into changed 1-indexed line ranges.

    Handles both `-U0` (zero-context) and standard `-U3` unified diffs accurately by
    tracking exact `+`/`-` lines inside each hunk body whenever body lines are present.
    """
    if not diff_text:
        return []

    changed_lines: list[int] = []
    lines = split_lines(diff_text)
    idx = 0
    total = len(lines)

    while idx < total:
        line = lines[idx]
        match = _HUNK_HEADER_RE.match(line)
        if not match:
            idx += 1
            continue

        new_start = int(match.group(3))
        new_count = int(match.group(4)) if match.group(4) is not None else 1
        idx += 1

        # Collect body lines until next hunk header or next diff file header.
        body_lines: list[str] = []
        while idx < total:
            cur = lines[idx]
            if _HUNK_HEADER_RE.match(cur) or cur.startswith("diff --git "):
                break
            body_lines.append(cur)
            idx += 1

        has_change_markers = any(
            (bl.startswith("+") and not bl.startswith("+++ "))
            or (bl.startswith("-") and not bl.startswith("--- "))
            or bl.startswith(" ")
            for bl in body_lines
        )

        if not has_change_markers:
            # Header-only diff snippet fallback.
            if new_count == 0:
                changed_lines.append(max(1, new_start))
            else:
                changed_lines.extend(range(max(1, new_start), new_start + new_count))
            continue

        cur_new_line = max(1, new_start) if new_count > 0 else new_start
        pending_deletion = False
        saw_addition_after_deletion = False

        for bl in body_lines:
            if bl.startswith(("+++ ", "--- ")):
                continue
            if bl.startswith("\\"):
                # "\ No newline at end of file"
                continue
            if bl.startswith("+"):
                if new_count == 0 and cur_new_line == 0:
                    cur_new_line = 1
                changed_lines.append(max(1, cur_new_line))
                cur_new_line += 1
                if pending_deletion:
                    saw_addition_after_deletion = True
            elif bl.startswith("-"):
                pending_deletion = True
            elif bl.startswith(" "):
                if pending_deletion and not saw_addition_after_deletion:
                    # Pure deletion block: anchor to the line immediately preceding it.
                    anchor_line = max(1, cur_new_line - 1) if cur_new_line > 1 else 1
                    changed_lines.append(anchor_line)
                pending_deletion = False
                saw_addition_after_deletion = False
                cur_new_line += 1

        if pending_deletion and not saw_addition_after_deletion:
            if new_count == 0:
                changed_lines.append(max(1, new_start))
            else:
                anchor_line = max(1, cur_new_line - 1) if cur_new_line > 1 else 1
                changed_lines.append(anchor_line)

    return _merge_line_numbers(changed_lines)


def parse_multi_file_diff(diff_text: str) -> dict[str, list[DiffHunkRange]]:
    """Parse multi-file `git diff` output into `{file_path: [DiffHunkRange, ...]}`."""
    if not diff_text:
        return {}

    result: dict[str, list[DiffHunkRange]] = {}
    for file_diff in split_files(diff_text):
        path = _normalize_path(file_diff.path)
        hunks = result.setdefault(path, [])
        if not file_diff.is_deleted:
            hunks.extend(parse_diff_hunks("\n".join(file_diff.lines)))

    return {path: _merge_ranges(hunks) for path, hunks in result.items()}


def _innermost_symbol_for_line(
    symbols: Sequence[SymbolInfo],
    line_num: int,
) -> SymbolInfo | None:
    best: SymbolInfo | None = None
    best_key: tuple[int, int] | None = None
    for sym in symbols:
        if sym.start_line <= line_num <= sym.end_line:
            span = sym.end_line - sym.start_line
            depth = sym.qualname.count(".")
            # Prefer smallest span, then deepest nesting.
            key = (span, -depth)
            if best_key is None or key < best_key:
                best = sym
                best_key = key
    return best


def map_line_ranges_to_symbols(
    symbols: Sequence[SymbolInfo],
    ranges: Sequence[DiffHunkRange | tuple[int, int]],
    *,
    source: str | None = None,
) -> list[SymbolInfo]:
    """Map 1-indexed inclusive line ranges to the exact enclosing AST symbol(s).

    For each modified line, selects the innermost enclosing symbol. When `source`
    is provided, blank lines inside a multi-line range are skipped unless all lines
    in that range are blank, preventing spurious parent-class matches across method
    separators.
    """
    if not symbols or not ranges:
        return []

    source_lines = split_lines(source) if source is not None else None
    matched: list[SymbolInfo] = []
    seen_ids: set[str] = set()

    for raw_range in ranges:
        if isinstance(raw_range, DiffHunkRange):
            start_line, end_line = raw_range.start_line, raw_range.end_line
        else:
            start_line, end_line = raw_range
        if end_line < start_line:
            start_line, end_line = end_line, start_line

        candidate_lines = list(range(max(1, start_line), max(1, end_line) + 1))
        if source_lines is not None and len(candidate_lines) > 1:
            non_blank = [
                ln
                for ln in candidate_lines
                if 1 <= ln <= len(source_lines) and source_lines[ln - 1].strip()
            ]
            if non_blank:
                candidate_lines = non_blank

        for ln in candidate_lines:
            sym = _innermost_symbol_for_line(symbols, ln)
            if sym is not None and sym.symbol_id not in seen_ids:
                seen_ids.add(sym.symbol_id)
                matched.append(sym)

    return matched


def map_diff_to_symbols(
    source: str,
    file_path: str,
    diff_text: str,
) -> list[SymbolInfo]:
    """Extract symbols from `source` and return those touched by `diff_text`."""
    symbols = extract_symbols(source, file_path)
    if not symbols:
        return []
    ranges = parse_diff_hunks(diff_text)
    if not ranges:
        return []
    return map_line_ranges_to_symbols(symbols, ranges, source=source)
