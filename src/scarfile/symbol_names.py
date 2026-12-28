"""Compare symbol IDs, which look like `src/app.py::Class.method`.

If a file has several symbols with the same name, parentheses tell them apart:
`Gson.java::Gson.toJson(Object,Type)`. The name without them stands for all of them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_PARENTHESES_RE = re.compile(r"\([^()]*\)")


def plain_id(symbol_id: str) -> str:
    """Return a symbol ID without the parentheses that tell repeated names apart."""
    file_part, separator, qualname = symbol_id.partition("::")
    return f"{file_part}{separator}{_PARENTHESES_RE.sub('', qualname)}"


def is_same_symbol(first: str, second: str) -> bool:
    """Return True if two IDs mean the same symbol, or one means all symbols with that name.

    A scar keeps its ID when an overload is added or removed later, so both forms have to match.
    """
    if first == second:
        return True
    plain = plain_id(first)
    return plain == plain_id(second) and plain in (first, second)


def ancestor_symbol_ids(symbol_id: str) -> list[str]:
    """Return enclosing ancestor symbol IDs for a canonical `<file>::<A.B.c>` symbol_id.

    The ancestors of a method inside `A.b(int)` include `A.b`, which stands for every overload.
    """
    if "::" not in symbol_id:
        return []
    file_part, qualname = symbol_id.split("::", 1)
    parts = qualname.split(".")
    if len(parts) <= 1:
        return []
    ancestors = [f"{file_part}::{'.'.join(parts[:i])}" for i in range(1, len(parts))]
    # A dict keeps the order and drops duplicates.
    return list(dict.fromkeys(name for full in ancestors for name in (full, plain_id(full))))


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
        return (
            not symbol_id
            or symbol_id in self._around
            or any(is_same_symbol(symbol_id, touched) for touched in self._touched)
        )
