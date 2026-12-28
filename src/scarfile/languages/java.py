"""Symbols in Java source."""

from __future__ import annotations

from tree_sitter import Node

from scarfile.symbols import SymbolInfo, make_symbol, node_text

_KINDS: dict[str, str] = {
    "class_declaration": "class",
    "interface_declaration": "interface",
    "record_declaration": "record",
    "enum_declaration": "enum",
    "annotation_type_declaration": "annotation",
    "method_declaration": "method",
    "constructor_declaration": "constructor",
    "compact_constructor_declaration": "constructor",
    "annotation_type_element_declaration": "method",
}


def _walk(
    node: Node,
    *,
    file_path: str,
    scope: tuple[str, ...],
    out: list[SymbolInfo],
) -> None:
    kind = _KINDS.get(node.type)
    name = node_text(node.child_by_field_name("name")) if kind is not None else ""
    if kind is not None and name:
        out.append(make_symbol(node, file_path=file_path, name=name, scope=scope, kind=kind))
        scope = (*scope, name)

    for child in node.named_children:
        _walk(child, file_path=file_path, scope=scope, out=out)


def collect_symbols(root: Node, file_path: str) -> list[SymbolInfo]:
    """Return every symbol below a parsed Java file."""
    symbols: list[SymbolInfo] = []
    _walk(root, file_path=file_path, scope=(), out=symbols)
    return symbols
