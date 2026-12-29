"""Keep pinned rules attached to their code when files move."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace

from scarfile.store import PinnedRule


def moved_symbol_id(symbol_id: str, file_path: str) -> str:
    """Return the ID a symbol has in another file. An empty ID stands for the whole file."""
    _, separator, qualname = symbol_id.partition("::")
    return f"{file_path}{separator}{qualname}" if separator else symbol_id


def follow_renames(
    rules: Iterable[PinnedRule], current_path: Callable[[str], str]
) -> list[PinnedRule]:
    """Return the rules with the paths their files have now.

    `rules.json` keeps the path the rule was pinned to, so this is needed whenever rules are read.
    """
    followed = []
    for rule in rules:
        path = current_path(rule.file_path)
        if path != rule.file_path:
            rule = replace(rule, file_path=path, symbol_id=moved_symbol_id(rule.symbol_id, path))
        followed.append(rule)
    return followed
