"""Symbols in Rust source."""

from __future__ import annotations

from tree_sitter import Node

from scarfile.symbols import SymbolInfo, make_symbol, node_text

_KINDS: dict[str, str] = {
    "function_item": "function",
    "struct_item": "struct",
    "enum_item": "enum",
    "union_item": "union",
    "type_item": "type",
}


def _walk(
    node: Node,
    *,
    file_path: str,
    scope: tuple[str, ...],
    out: list[SymbolInfo],
) -> None:
    kind = _KINDS.get(node.type)
    if kind is not None:
        name = node_text(node.child_by_field_name("name"))
        if name:
            out.append(make_symbol(node, file_path=file_path, name=name, scope=scope, kind=kind))
            scope = (*scope, name)

    for child in node.named_children:
        _walk(child, file_path=file_path, scope=scope, out=out)


def collect_symbols(root: Node, file_path: str) -> list[SymbolInfo]:
    """Return every symbol below a parsed Rust file."""
    symbols: list[SymbolInfo] = []
    _walk(root, file_path=file_path, scope=(), out=symbols)
    return symbols
