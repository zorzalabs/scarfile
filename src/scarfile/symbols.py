"""The symbol record shared by every language walker."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace

from tree_sitter import Node


@dataclass(frozen=True)
class SymbolInfo:
    """Extracted AST symbol with 1-indexed inclusive line span and canonical symbol_id.

    `variant` is what tells it apart from others with the same name, such as its parameter types.
    """

    file_path: str
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    symbol_id: str
    variant: str | None = None


def node_text(node: Node | None) -> str:
    """Return the stripped source text of a node, or an empty string."""
    if node is None or node.text is None:
        return ""
    return node.text.decode("utf-8", errors="replace").strip()


def make_symbol(
    node: Node,
    *,
    file_path: str,
    name: str,
    scope: tuple[str, ...],
    kind: str,
    start_line: int | None = None,
    variant: str | None = None,
) -> SymbolInfo:
    """Build the symbol for a definition node, with the ID `<file_path>::<scope>.<name>`.

    `start_line` moves the start up, for decorators that sit outside the node.
    """
    qualname = ".".join((*scope, name))
    return SymbolInfo(
        file_path=file_path,
        name=name,
        qualname=qualname,
        kind=kind,
        start_line=start_line if start_line is not None else node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        symbol_id=f"{file_path}::{qualname}",
        variant=variant,
    )


def separate_repeated_names(symbols: Sequence[SymbolInfo]) -> list[SymbolInfo]:
    """Add the variant to names a file uses more than once, e.g. `Gson.toJson(Object,Type)`.

    Names used once stay short, so a changed signature doesn't cut them off from their history.
    Repeats that no variant tells apart keep sharing one ID. Expects outer symbols before inner ones.
    """
    variants: dict[str, set[str | None]] = defaultdict(set)
    for symbol in symbols:
        variants[symbol.symbol_id].add(symbol.variant)

    separated: list[SymbolInfo] = []
    around: list[tuple[SymbolInfo, str]] = []  # The enclosing symbols, with their new names.
    for symbol in symbols:
        while around and not encloses(around[-1][0], symbol):
            around.pop()
        qualname = symbol.qualname
        if around:
            outer, outer_name = around[-1]
            qualname = outer_name + qualname[len(outer.qualname) :]
        if symbol.variant is not None and len(variants[symbol.symbol_id]) > 1:
            qualname += f"({symbol.variant})"
        around.append((symbol, qualname))
        separated.append(
            replace(symbol, qualname=qualname, symbol_id=f"{symbol.file_path}::{qualname}")
        )
    return separated


def encloses(outer: SymbolInfo, inner: SymbolInfo) -> bool:
    """Return True if `inner` is defined inside `outer`, by its lines and its name."""
    return (
        outer.start_line <= inner.start_line
        and inner.end_line <= outer.end_line
        and inner.qualname.startswith(f"{outer.qualname}.")
    )
