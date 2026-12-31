"""Tell a file or symbol without scars from one that doesn't exist."""

from __future__ import annotations

from pathlib import Path

from scarfile.ast_anchor import extract_symbols
from scarfile.checker import read_current_source
from scarfile.git_miner import list_tracked_files
from scarfile.store import ScarStore, is_part_of
from scarfile.suggest import close_matches


def describe_unknown(
    repo_root: Path | None, db_path: Path, file_path: str, symbol: str | None, *, kind: str = "file"
) -> str | None:
    """Say that a file or symbol doesn't exist and suggest similar names, or return None if it does."""
    files = set(list_tracked_files(repo_root)) if repo_root is not None else set()
    stored_symbols: list[str] = []
    if db_path.exists():
        with ScarStore(db_path) as store:
            files |= store.get_known_files()
            stored_symbols = [
                detail.invariant.symbol_id for detail in store.get_invariants_for_file(file_path)
            ]
    on_disk = repo_root is not None and (repo_root / file_path).exists()
    if file_path not in files and not on_disk:
        return _describe(kind, file_path, close_matches(file_path, files, separator="/"))
    if symbol is None:
        return None

    source = read_current_source(repo_root, file_path) if repo_root is not None else None
    symbols = {info.symbol_id for info in extract_symbols(source or "", file_path)}
    symbols |= {symbol_id for symbol_id in stored_symbols if symbol_id}
    # Without any symbols, the language isn't supported, so there is no telling.
    if not symbols or any(is_part_of(known, file_path, symbol) for known in symbols):
        return None
    names = [known.partition("::")[2] for known in symbols]
    return _describe(f"symbol in {file_path}", symbol, close_matches(symbol, names, separator="."))


def _describe(kind: str, name: str, suggestions: list[str]) -> str:
    message = f"There is no {kind} called {name}."
    if suggestions:
        message += f" Did you mean {' or '.join(suggestions)}?"
    return message
