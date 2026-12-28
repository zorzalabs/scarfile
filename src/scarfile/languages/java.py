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


def _value_kind(node: Node) -> str | None:
    """Return the kind of a variable or enum constant that holds code, or None for plain values."""
    if node.type == "enum_constant":
        return "class" if node.child_by_field_name("body") is not None else None
    if node.type != "variable_declarator":
        return None
    value = node.child_by_field_name("value")
    if value is None:
        return None
    if value.type == "lambda_expression":
        return "function"
    if value.type == "object_creation_expression" and any(
        child.type == "class_body" for child in value.named_children
    ):
        return "class"
    return None


def _walk(
    node: Node,
    *,
    file_path: str,
    scope: tuple[str, ...],
    out: list[SymbolInfo],
) -> None:
    kind = _KINDS.get(node.type) or _value_kind(node)
    name = node_text(node.child_by_field_name("name")) if kind is not None else ""
    if kind is not None and name:
        # The type and annotations of a variable sit outside its declarator.
        whole = node.parent if node.type == "variable_declarator" and node.parent else node
        out.append(make_symbol(whole, file_path=file_path, name=name, scope=scope, kind=kind))
        scope = (*scope, name)

    for child in node.named_children:
        _walk(child, file_path=file_path, scope=scope, out=out)


def collect_symbols(root: Node, file_path: str) -> list[SymbolInfo]:
    """Return every symbol below a parsed Java file."""
    symbols: list[SymbolInfo] = []
    _walk(root, file_path=file_path, scope=(), out=symbols)
    return symbols
