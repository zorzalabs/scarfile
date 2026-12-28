"""Registry of supported languages, with one walker module per language family."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import tree_sitter_go
import tree_sitter_java
import tree_sitter_python
import tree_sitter_rust
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from scarfile.languages import go, java, python, rust, typescript
from scarfile.symbols import SymbolInfo


@dataclass(frozen=True)
class LanguageSpec:
    """How to recognise, parse and walk one grammar."""

    key: str
    extensions: frozenset[str]
    grammar: Callable[[], object]
    collect_symbols: Callable[[Node, str], list[SymbolInfo]]


LANGUAGES: tuple[LanguageSpec, ...] = (
    LanguageSpec(
        key="python",
        extensions=frozenset({".py"}),
        grammar=tree_sitter_python.language,
        collect_symbols=python.collect_symbols,
    ),
    LanguageSpec(
        key="typescript",
        extensions=frozenset({".ts", ".mts", ".cts"}),
        grammar=tree_sitter_typescript.language_typescript,
        collect_symbols=typescript.collect_symbols,
    ),
    # The TSX grammar also parses plain JavaScript and JSX.
    LanguageSpec(
        key="tsx",
        extensions=frozenset({".tsx", ".js", ".jsx", ".mjs", ".cjs"}),
        grammar=tree_sitter_typescript.language_tsx,
        collect_symbols=typescript.collect_symbols,
    ),
    LanguageSpec(
        key="go",
        extensions=frozenset({".go"}),
        grammar=tree_sitter_go.language,
        collect_symbols=go.collect_symbols,
    ),
    LanguageSpec(
        key="rust",
        extensions=frozenset({".rs"}),
        grammar=tree_sitter_rust.language,
        collect_symbols=rust.collect_symbols,
    ),
    LanguageSpec(
        key="java",
        extensions=frozenset({".java"}),
        grammar=tree_sitter_java.language,
        collect_symbols=java.collect_symbols,
    ),
)

_BY_EXTENSION: dict[str, LanguageSpec] = {
    extension: spec for spec in LANGUAGES for extension in spec.extensions
}


def language_for_file(file_path: str) -> LanguageSpec | None:
    """Return the language of a file path, or None if it isn't supported."""
    return _BY_EXTENSION.get(Path(file_path).suffix.lower())


@cache
def _load_language(spec: LanguageSpec) -> Language:
    return Language(spec.grammar())


def parser_for(spec: LanguageSpec) -> Parser:
    """Return a new parser for a language. The grammar itself is loaded once."""
    return Parser(_load_language(spec))
