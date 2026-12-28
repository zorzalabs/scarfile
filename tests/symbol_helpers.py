"""Helpers for checking which symbols a source file has."""

from __future__ import annotations

from scarfile.ast_anchor import extract_symbols


def spans(source: str, file_path: str) -> dict[str, tuple[str, int, int]]:
    """Return `{qualname: (kind, start_line, end_line)}` for a source file."""
    return {
        sym.qualname: (sym.kind, sym.start_line, sym.end_line)
        for sym in extract_symbols(source, file_path)
    }
