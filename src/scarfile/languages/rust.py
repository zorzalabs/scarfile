"""Symbols in Rust source."""

from __future__ import annotations

from tree_sitter import Node

from scarfile.symbols import SymbolInfo, make_symbol, node_text

_KINDS: dict[str, str] = {
    "function_item": "function",
    "function_signature_item": "function",
    "let_declaration": "function",
    "struct_item": "struct",
    "enum_item": "enum",
    "union_item": "union",
    "trait_item": "trait",
    "type_item": "type",
    "impl_item": "impl",
    "mod_item": "module",
    "macro_definition": "macro",
}
_COMMENTS: frozenset[str] = frozenset({"line_comment", "block_comment"})
_TYPES_WITH_METHODS: frozenset[str] = frozenset({"impl_item", "trait_item"})


def _type_name(node: Node | None) -> str:
    """Return the bare name of a type, e.g. `Walk` for `&mut walk::Walk<P>`.

    Returns "" for types without a name of their own, such as tuples and slices.
    """
    while node is not None:
        match node.type:
            case "type_identifier" | "primitive_type":
                return node_text(node)
            case "generic_type" | "reference_type":
                node = node.child_by_field_name("type")
            case "scoped_type_identifier":
                node = node.child_by_field_name("name")
            case "dynamic_type":
                node = node.child_by_field_name("trait")
            case "bounded_type":  # dyn Read + Send
                node = node.named_children[0]
            case _:
                return ""
    return ""


def _closure_name(binding: Node) -> str:
    """Return the variable a closure is bound to, or "" if the value isn't a closure."""
    value = binding.child_by_field_name("value")
    pattern = binding.child_by_field_name("pattern")
    if value is None or value.type != "closure_expression":
        return ""
    return node_text(pattern) if pattern is not None and pattern.type == "identifier" else ""


def _name(node: Node) -> str:
    """Return a definition's name. An impl block goes by the type it is for."""
    if node.type == "let_declaration":
        return _closure_name(node)
    if node.type == "mod_item" and node.child_by_field_name("body") is None:
        return ""  # `mod walk;` only points to another file.
    if node.type != "impl_item":
        return node_text(node.child_by_field_name("name"))
    return _type_name(node.child_by_field_name("type")) or _type_name(
        node.child_by_field_name("trait")
    )


def _walk(
    node: Node,
    *,
    file_path: str,
    scope: tuple[str, ...],
    out: list[SymbolInfo],
    in_type: bool = False,
    start_line: int | None = None,
) -> None:
    kind = _KINDS.get(node.type)
    name = _name(node) if kind is not None else ""
    if kind is not None and name:
        if kind == "function" and in_type:
            kind = "method"
        out.append(
            make_symbol(
                node,
                file_path=file_path,
                name=name,
                scope=scope,
                kind=kind,
                start_line=start_line,
            )
        )
        scope = (*scope, name)
        in_type = node.type in _TYPES_WITH_METHODS

    # Attributes are siblings in front of the item they belong to.
    attribute_line: int | None = None
    for child in node.named_children:
        if child.type == "attribute_item":
            if attribute_line is None:
                attribute_line = child.start_point.row + 1
            continue
        if child.type in _COMMENTS:
            continue
        _walk(
            child,
            file_path=file_path,
            scope=scope,
            out=out,
            in_type=in_type,
            start_line=attribute_line,
        )
        attribute_line = None


def collect_symbols(root: Node, file_path: str) -> list[SymbolInfo]:
    """Return every symbol below a parsed Rust file."""
    symbols: list[SymbolInfo] = []
    _walk(root, file_path=file_path, scope=(), out=symbols)
    return symbols
