"""Decide which symbols to trust in a file with syntax errors.

Tree-sitter always returns a tree. After an error, two things in it are often wrong: a function with a missing
brace swallows the ones behind it, and methods lose their class. The indentation still shows both.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from tree_sitter import Node

from scarfile.symbols import SymbolInfo, encloses

# At the indentation of a definition, these continue it: the end of a parameter list, a `where` clause, a brace.
_CONTINUATIONS = (")", "]", "{", "where")


@dataclass(frozen=True)
class _Corrected:
    parsed: SymbolInfo
    symbol: SymbolInfo
    is_doubtful: bool


def _error_lines(root: Node) -> list[int]:
    """Return every line where something is wrong or missing, in order."""
    lines: list[int] = []
    pending = [root]
    while pending:
        node = pending.pop()
        if node.is_error or node.is_missing:
            lines.append(node.start_point.row + 1)
        pending.extend(child for child in node.children if child.has_error)
    return sorted(lines)


def _indentation(line: str) -> int:
    return len(line) - len(line.lstrip())


def _last_line(symbol: SymbolInfo, lines: Sequence[str]) -> int:
    """Return where a symbol ends, judged by the indentation."""
    own = _indentation(lines[symbol.start_line - 1])
    entered = False
    end = symbol.start_line
    for number in range(symbol.start_line + 1, symbol.end_line + 1):
        line = lines[number - 1]
        if not line.strip():
            continue
        if _indentation(line) > own:
            entered = True
        elif line.lstrip().startswith("}"):
            return number
        elif entered and not line.lstrip().startswith(_CONTINUATIONS):
            return end
        end = number
    return end


def trusted_symbols(
    symbols: Sequence[SymbolInfo], root: Node, lines: Sequence[str]
) -> list[SymbolInfo]:
    """Return the symbols of a broken file with corrected ends and names, without the doubtful ones.

    Expects outer symbols before inner ones.
    """
    errors = _error_lines(root)
    trusted: list[SymbolInfo] = []
    around: list[_Corrected] = []  # The symbols around the current one, outermost first.
    for parsed in symbols:
        while around and not encloses(around[-1].parsed, parsed):
            around.pop()
        name = parsed.qualname
        if around:
            name = name[len(around[-1].parsed.qualname) + 1 :]
        # Leave out the symbols that only swallowed this one.
        outer = next(
            (item for item in reversed(around) if parsed.start_line <= item.symbol.end_line), None
        )
        qualname = f"{outer.symbol.qualname}.{name}" if outer else name
        end_line = parsed.end_line
        if any(parsed.start_line <= line <= parsed.end_line for line in errors):
            end_line = _last_line(parsed, lines)
        symbol = replace(
            parsed,
            qualname=qualname,
            symbol_id=f"{parsed.file_path}::{qualname}",
            end_line=end_line,
        )
        # An indented definition with nothing around it has lost its class.
        is_doubtful = (
            outer.is_doubtful
            if outer
            else qualname == parsed.name
            and _indentation(lines[parsed.start_line - 1]) > 0
        )
        around.append(_Corrected(parsed, symbol, is_doubtful))
        if not is_doubtful:
            trusted.append(symbol)
    return trusted
