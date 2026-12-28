"""Compare symbol IDs, which look like `src/app.py::Class.method`."""

from __future__ import annotations

from collections.abc import Iterable


def ancestor_symbol_ids(symbol_id: str) -> list[str]:
    """Return enclosing ancestor symbol IDs for a canonical `<file>::<A.B.c>` symbol_id."""
    if "::" not in symbol_id:
        return []
    file_part, qualname = symbol_id.split("::", 1)
    parts = qualname.split(".")
    if len(parts) <= 1:
        return []
    return [f"{file_part}::{'.'.join(parts[:i])}" for i in range(1, len(parts))]


class TouchedSymbols:
    """The symbols a change touches in one file, and what is recorded for them."""

    def __init__(self, symbol_ids: Iterable[str]) -> None:
        self._touched = frozenset(symbol_ids)
        self._around = frozenset(
            ancestor for symbol_id in self._touched for ancestor in ancestor_symbol_ids(symbol_id)
        )

    def is_covered_by(self, symbol_id: str) -> bool:
        """Return True if a scar or rule for this symbol applies to the change.

        Something recorded for a class also applies to its methods. An empty ID stands for the whole file.
        """
        return not symbol_id or symbol_id in self._touched or symbol_id in self._around
