"""Symbols in Java source."""

from __future__ import annotations

import re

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
# Longer parameter lists are cut, because nobody can read a name with twenty types in it.
_MAX_TYPES = 5
_TYPES_KEPT = 3
_TYPE_ARGUMENTS_RE = re.compile(r"<[^<>]*>")


def _short_type(node: Node | None) -> str:
    """Return a type without its package, annotations and type arguments, e.g. `Entry[]`."""
    text = node_text(node)
    while "<" in text:
        shorter = _TYPE_ARGUMENTS_RE.sub("", text)
        if shorter == text:
            break
        text = shorter
    words = text.partition("[")[0].replace(".", " ").split()
    return (words[-1] if words else "") + "[]" * text.count("[")


def _parameter_types(node: Node) -> str | None:
    """Return what tells overloads apart, e.g. `Object,Type`, or None if there is no parameter list.

    A long list keeps its first types and the number of the others: `Excluder,Map,List,+18`.
    """
    parameters = node.child_by_field_name("parameters")
    if parameters is None or node.type not in ("method_declaration", "constructor_declaration"):
        return None
    types: list[str] = []
    for parameter in parameters.named_children:
        if parameter.type == "formal_parameter":
            dimensions = node_text(parameter.child_by_field_name("dimensions")).count("[")
            types.append(_short_type(parameter.child_by_field_name("type")) + "[]" * dimensions)
        elif parameter.type == "spread_parameter":
            written = (
                child
                for child in parameter.named_children
                if child.type not in ("modifiers", "variable_declarator")
            )
            types.append(_short_type(next(written, None)) + "[]")
    if len(types) > _MAX_TYPES:
        types = [*types[:_TYPES_KEPT], f"+{len(types) - _TYPES_KEPT}"]
    return ",".join(types)


def _value_kind(node: Node) -> str | None:
    """Return the kind of a variable or enum constant that holds code, or None for plain values."""
    if node.type == "enum_constant":
        return "class" if node.child_by_field_name("body") is not None else None
    if node.type != "variable_declarator":
        return None
    value = node.child_by_field_name("value")
    while value is not None and value.type == "method_invocation":
        value = value.child_by_field_name("object")  # new Adapter() {...}.nullSafe()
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
        out.append(
            make_symbol(
                whole,
                file_path=file_path,
                name=name,
                scope=scope,
                kind=kind,
                variant=_parameter_types(node),
            )
        )
        scope = (*scope, name)

    for child in node.named_children:
        _walk(child, file_path=file_path, scope=scope, out=out)


def collect_symbols(root: Node, file_path: str) -> list[SymbolInfo]:
    """Return every symbol below a parsed Java file."""
    symbols: list[SymbolInfo] = []
    _walk(root, file_path=file_path, scope=(), out=symbols)
    return symbols
