"""Read-only stdio MCP server exposing scarfile invariants, diff risk, and search."""

from __future__ import annotations

import logging
import os
import sqlite3
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from scarfile.checker import check_repository, parse_unified_diff
from scarfile.explain import rules_that_apply
from scarfile.git_miner import GitMinerError, get_uncommitted_diff, resolve_repo_root
from scarfile.index_age import describe_index_age
from scarfile.mcp_answers import (
    MAX_ENTRIES_ASKED_FOR,
    DiffAnswer,
    DiffWarning,
    Rule,
    Scar,
    SearchAnswer,
    SymbolAnswer,
    TopAnswer,
    fit,
    list_files,
    shorten,
    summarize_check,
    summarize_search,
    summarize_target,
    summarize_top,
)
from scarfile.pinned_rules import follow_renames
from scarfile.ranking import rank_scars, rank_spots, scars_in_path, severity_of
from scarfile.store import (
    DEFAULT_DB_RELATIVE_PATH,
    DEFAULT_RULES_RELATIVE_PATH,
    BrokenFileError,
    InvariantDetail,
    PinnedRule,
    RuleStore,
    ScarStore,
    canonicalize_symbol_id,
    describe_index_error,
    is_index_outdated,
    is_part_of,
    normalize_repo_path,
)
from scarfile.symbol_names import ancestor_symbol_ids
from scarfile.targets import describe_unknown

logger = logging.getLogger("scarfile.mcp_server")

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

@dataclass(frozen=True)
class _RepoContext:
    """Resolved repository paths and store availability (read-only)."""

    repo_root: Path
    db_path: Path
    rules_path: Path
    db_exists: bool
    rules_exists: bool
    db_outdated: bool = False

    @property
    def auto_hint(self) -> str | None:
        """Say what is wrong with the index and which command to run, or return None."""
        if not self.db_exists:
            problem = "There is no index yet, so nobody knows what broke here."
        elif self.db_outdated:
            problem = "Another version of scarfile made the index, so some results may be wrong."
        else:
            with _reading_index(), ScarStore(self.db_path) as store:
                age = describe_index_age(self.repo_root, store)
            if age is None:
                return None
            problem = f"The index is old: {age}."
        return f"{problem} Run `{_scan_command(self.repo_root)}` in a terminal."


def _scan_command(repo_root: Path) -> str:
    # A path without spaces needs no quotes in any shell. Double quotes work in all of them.
    path = str(repo_root)
    return f'scarfile scan "{path}"' if " " in path else f"scarfile scan {path}"


def _configure_stderr_logging() -> None:
    """Ensure all Python logging is routed strictly to stderr (never stdout)."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        stream = getattr(handler, "stream", None)
        if stream is sys.stdout:
            root.removeHandler(handler)
    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    root.setLevel(logging.WARNING)


def _resolve_repo_context(repo_path: str) -> _RepoContext:
    """Resolve target git repository and check `.scarfile/` files without creating anything."""
    try:
        repo_root = resolve_repo_root(Path(repo_path))
    except GitMinerError as exc:
        raise ToolError(f"{exc}. Pass the path of a git repository as repo_path.") from exc

    db_path = repo_root / DEFAULT_DB_RELATIVE_PATH
    rules_path = repo_root / DEFAULT_RULES_RELATIVE_PATH
    return _RepoContext(
        repo_root=repo_root,
        db_path=db_path,
        rules_path=rules_path,
        db_exists=db_path.is_file(),
        rules_exists=rules_path.is_file(),
        db_outdated=is_index_outdated(db_path),
    )


def _path_in_repo(file_path: str, repo_root: Path) -> str:
    """Return a path relative to the repository, or stop if it points outside of it."""
    candidate = Path(file_path)
    if candidate.is_absolute():
        # Only the directory is resolved, so a symlink keeps its own name.
        absolute = candidate.parent.resolve() / candidate.name
        try:
            relative = os.path.relpath(absolute, repo_root)
        except ValueError:
            relative = str(absolute)  # On another drive on Windows.
    else:
        relative = os.path.normpath(normalize_repo_path(file_path) or ".")
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise ToolError(f"{file_path} is outside of the repository {repo_root}.")
    return path.as_posix()


@contextmanager
def _reading_index() -> Iterator[None]:
    try:
        yield
    except sqlite3.Error as exc:
        raise ToolError(describe_index_error(exc)) from exc


def _load_pinned_rules(ctx: _RepoContext) -> list[PinnedRule]:
    if not ctx.rules_exists:
        return []
    try:
        rules = RuleStore(ctx.rules_path).load()
    except (BrokenFileError, OSError) as exc:
        # Without its rules, an answer would look safer than it is.
        raise ToolError(str(exc)) from exc
    if not rules or not ctx.db_exists:
        return rules
    with _reading_index(), ScarStore(ctx.db_path) as store:
        return follow_renames(
            rules,
            lambda path: store.find_moved_file(path, lambda name: (ctx.repo_root / name).exists()),
        )


def _serialize_rule(rule: PinnedRule) -> Rule:
    return {
        "id": rule.id,
        "file_path": rule.file_path,
        "symbol_id": rule.symbol_id,
        "signal_type": "pinned",
        "severity": severity_of("pinned"),
        "confidence": 1.0,
        "rule": rule.rule,
        "created_at": rule.created_at,
    }


def _serialize_invariant(detail: InvariantDetail) -> Scar:
    inv = detail.invariant
    return {
        "file_path": inv.file_path,
        "symbol_id": inv.symbol_id,
        "signal_type": inv.signal_type,
        "severity": severity_of(inv.signal_type),
        "confidence": inv.confidence,
        "summary": shorten(inv.summary),
        "commit_hash": inv.commit_hash,
        "authored_at": detail.authored_at,
    }


def _check_limit(limit: int | None) -> int | None:
    if limit is not None and limit < 1:
        raise ToolError("limit has to be 1 or more.")
    return min(limit, MAX_ENTRIES_ASKED_FOR) if limit is not None else None


def _page(
    rules: Sequence[PinnedRule], scars: Sequence[InvariantDetail], start: int, end: int
) -> dict[str, list[dict[str, Any]]]:
    """Return the entries from `start` to `end`, counting the rules first."""
    first_scar = max(0, start - len(rules))
    return {
        "pinned_rules": [_serialize_rule(rule) for rule in rules[start:end]],
        "invariants": [
            _serialize_invariant(detail) for detail in scars[first_scar : max(0, end - len(rules))]
        ],
    }


def _match_pinned_rules_for_query(
    rules: list[PinnedRule],
    query: str,
) -> list[PinnedRule]:
    tokens = [
        tok.rstrip("*").lower()
        for tok in query.split()
        if tok.rstrip("*").strip()
    ]
    if not tokens:
        return []

    phrase = " ".join(tokens)
    scored: list[tuple[int, str, PinnedRule]] = []
    for rule in rules:
        haystack = f"{rule.file_path} {rule.symbol_id} {rule.rule}".lower()
        if all(tok in haystack for tok in tokens):
            rule_lower = rule.rule.lower()
            rank = 0 if phrase in rule_lower else 1
            scored.append((rank, rule.created_at, rule))

    # Within the same relevance rank, show newest rules first.
    scored.sort(key=lambda item: item[1], reverse=True)
    scored.sort(key=lambda item: item[0])
    return [item[2] for item in scored]


mcp = MCPServer(
    name="scarfile",
    instructions=(
        "Local read-only repository memory of historical bugfixes, reverts, race conditions, "
        "workarounds, and human-pinned invariant rules. Always call check_symbol_invariants "
        "before editing or refactoring fragile functions, call check_diff_risk before finalizing "
        "a patch, use search_repo_scars to search past incidents, and use top_fragile_symbols to "
        "see where a repository breaks most. Read the summary of an answer first."
    ),
    log_level="WARNING",
)


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def check_symbol_invariants(
    file_path: str,
    symbol_name: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    repo_path: str = ".",
) -> SymbolAnswer:
    """Inspect historical bugfix scars and pinned invariant rules for a file or AST symbol.

    Call this tool BEFORE editing or refactoring fragile functions, methods, or classes
    to learn what regressions, reverts, race conditions, or workarounds previously happened
    there and which human-authored rules must be preserved. A class includes its methods, and a
    method includes what broke in the class itself.

    Args:
        file_path: Repo-relative (or absolute) path to the file, or `<file>::<symbol>`.
        symbol_name: Optional function, class, method name, qualname, or symbol_id to filter by.
        limit: How many entries to return, at most 100. By default, the most important ones that
            fit into a short answer.
        offset: Skip this many entries. An answer that isn't complete gives you the `next_offset`.
        repo_path: Path to the target git repository (defaults to current working directory).
    """
    limit = _check_limit(limit)
    ctx = _resolve_repo_context(repo_path)
    raw_file, _, symbol = file_path.partition("::")
    if symbol_name:
        symbol = symbol_name.rpartition("::")[2]
    symbol = symbol.strip()
    target_file = _path_in_repo(raw_file, ctx.repo_root)

    in_file: list[InvariantDetail] = []
    if ctx.db_exists:
        with _reading_index(), ScarStore(ctx.db_path) as store:
            in_file = store.get_invariants_for_file(target_file)
            if not in_file:
                target_file = store.get_current_path(target_file)
                in_file = store.get_invariants_for_file(target_file)
    details = [
        detail
        for detail in in_file
        if not symbol or is_part_of(detail.invariant.symbol_id, target_file, symbol)
    ]
    file_rules = [rule for rule in _load_pinned_rules(ctx) if rule.file_path == target_file]
    rules = rules_that_apply(file_rules, target_file, symbol or None)

    if not details and not any(
        not symbol or is_part_of(rule.symbol_id, target_file, symbol) for rule in rules
    ):
        with _reading_index():
            problem = describe_unknown(ctx.repo_root, ctx.db_path, target_file, symbol or None)
        if problem is not None:
            raise ToolError(problem)

    # What broke in the class itself can matter for each of its methods.
    around = ancestor_symbol_ids(canonicalize_symbol_id(target_file, symbol)) if symbol else ()
    ids = {detail.invariant.id for detail in details}
    scars = [
        scar.detail
        for scar in rank_scars(in_file)
        # Hotspots only sum up the others.
        if scar.detail.invariant.signal_type != "hotspot"
        and (scar.detail.invariant.id in ids or scar.detail.invariant.symbol_id in around)
    ]
    history = next(iter(rank_spots(details, by_file=True)), None)
    around_commits = {
        scar.invariant.commit_hash for scar in scars if scar.invariant.id not in ids
    }

    summary = summarize_target(
        f"{target_file}::{symbol}" if symbol else target_file,
        history,
        rules,
        around_count=len(around_commits),
        is_scanned=ctx.db_exists,
    )
    auto_hint = ctx.auto_hint

    def build(start: int, end: int) -> dict[str, Any]:
        return {
            "summary": summary,
            "auto_hint": auto_hint,
            "repo_root": str(ctx.repo_root),
            "file_path": target_file,
            "symbol_name": symbol or None,
            "scanned": ctx.db_exists,
            "has_rules": ctx.rules_exists,
            "risk_level": history.risk if history else "none",
            "total_count": len(rules) + len(scars),
            **_page(rules, scars, start, end),
        }

    return fit(build, len(rules) + len(scars), limit=limit, offset=offset)


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def check_diff_risk(
    diff_text: str | None = None,
    staged: bool = False,
    limit: int | None = None,
    offset: int = 0,
    repo_path: str = ".",
) -> DiffAnswer:
    """Check uncommitted changes, or a diff, against AST-anchored scars and pinned invariant rules.

    Call this tool without a diff before committing or finalizing changes to verify whether they
    modify any fragile symbols or files with historical regressions, reverts, or pinned
    rules. Pinned rules come first, then scars by how serious, recent and repeated they are.
    `risk_level` rates the scars of the most fragile place you change: high, medium, low or none.
    It doesn't cover pinned rules, which always apply.
    Scars that a person marked as reviewed for this version of the code are only counted.

    Args:
        diff_text: Unified diff text, such as a proposed patch. Leave it out to check everything in
            the repository that isn't committed yet.
        staged: Without a diff, check only what is staged for the next commit.
        limit: How many warnings to return, at most 100. By default, the most important ones that
            fit into a short answer.
        offset: Skip this many warnings. An answer that isn't complete gives you the `next_offset`.
        repo_path: Path to the target git repository (defaults to current working directory).
    """
    limit = _check_limit(limit)
    ctx = _resolve_repo_context(repo_path)
    if diff_text is not None and staged:
        raise ToolError("Pass either diff_text or staged, not both.")
    for path in parse_unified_diff(diff_text or ""):
        _path_in_repo(path, ctx.repo_root)
    try:
        if diff_text is None and not staged:
            diff_text = get_uncommitted_diff(ctx.repo_root)
        with _reading_index():
            result = check_repository(ctx.repo_root, staged=staged, diff_text=diff_text)
    except (BrokenFileError, GitMinerError) as exc:
        raise ToolError(str(exc)) from exc

    warnings: list[DiffWarning] = [
        {
            "kind": warning.kind,
            "severity": warning.severity,
            "signal_type": warning.signal_type,
            "confidence": warning.confidence,
            "file_path": warning.file_path,
            "symbol_id": warning.symbol_id,
            "message": warning.message if warning.rule_id else shorten(warning.message),
            "rule_id": warning.rule_id,
            "commit_hash": warning.commit_hash,
            "authored_at": warning.authored_at,
        }
        for warning in result.warnings
    ]

    auto_hint = ctx.auto_hint

    def build(start: int, end: int) -> dict[str, Any]:
        return {
            "summary": summarize_check(result),
            "auto_hint": auto_hint,
            "repo_root": str(ctx.repo_root),
            "scanned": ctx.db_exists,
            "has_rules": ctx.rules_exists,
            "risk_level": result.risk or "none",
            "modified_file_count": len(result.targets),
            "modified_files": list_files(result),
            "warning_count": len(warnings),
            "reviewed_count": len(result.reviewed),
            "warnings": warnings[start:end],
        }

    return fit(build, len(warnings), limit=limit, offset=offset)


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def search_repo_scars(
    query: str,
    limit: int | None = None,
    offset: int = 0,
    repo_path: str = ".",
) -> SearchAnswer:
    """Search mined git-history scars (FTS5) and pinned invariant rules across a repository.

    Use this tool to find past bugfixes, reverts, race conditions, issue references, or
    pinned rules related to a concept, error message, subsystem, or symbol name.

    Args:
        query: Free-text search query (supports prefix terms ending with `*`). An entry has to
            contain every word.
        limit: How many entries to return, at most 100. By default, the most important ones that
            fit into a short answer.
        offset: Skip this many entries. An answer that isn't complete gives you the `next_offset`.
        repo_path: Path to the target git repository (defaults to current working directory).
    """
    limit = _check_limit(limit)
    ctx = _resolve_repo_context(repo_path)
    cleaned_query = query.strip()

    rules = _match_pinned_rules_for_query(_load_pinned_rules(ctx), cleaned_query)
    scars: list[InvariantDetail] = []
    if ctx.db_exists:
        with _reading_index(), ScarStore(ctx.db_path) as store:
            found = store.search_invariants(cleaned_query, limit=-1)
        scars = [
            scar.detail
            for scar in rank_scars(found)
            # Hotspots only sum up the others.
            if scar.detail.invariant.signal_type != "hotspot"
        ]
    summary = summarize_search(cleaned_query, len(scars), len(rules), is_scanned=ctx.db_exists)
    auto_hint = ctx.auto_hint

    def build(start: int, end: int) -> dict[str, Any]:
        return {
            "summary": summary,
            "auto_hint": auto_hint,
            "repo_root": str(ctx.repo_root),
            "query": cleaned_query,
            "scanned": ctx.db_exists,
            "has_rules": ctx.rules_exists,
            "total_count": len(rules) + len(scars),
            **_page(rules, scars, start, end),
        }

    return fit(build, len(rules) + len(scars), limit=limit, offset=offset)


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def top_fragile_symbols(
    path: str = ".",
    limit: int | None = None,
    offset: int = 0,
    repo_path: str = ".",
) -> TopAnswer:
    """List the functions, classes and files that broke most often and most recently.

    Use this tool to find out where to be careful when you start working in an unfamiliar
    repository or directory, or to choose what to test or refactor first.

    Args:
        path: Only list places in this file or directory.
        limit: How many places to return, at most 100. By default, the most important ones that
            fit into a short answer.
        offset: Skip this many places. An answer that isn't complete gives you the `next_offset`.
        repo_path: Path to the target git repository (defaults to current working directory).
    """
    limit = _check_limit(limit)
    ctx = _resolve_repo_context(repo_path)
    target = _path_in_repo(path, ctx.repo_root)
    details: list[InvariantDetail] = []
    if ctx.db_exists:
        with _reading_index(), ScarStore(ctx.db_path) as store:
            details = scars_in_path(store.get_all_invariants(), target)
    if not details and not (ctx.repo_root / target).exists():
        raise ToolError(f"There is no file or directory called {target}.")
    spots = rank_spots(details)
    summary = summarize_top(target, spots, is_scanned=ctx.db_exists)
    auto_hint = ctx.auto_hint

    def build(start: int, end: int) -> dict[str, Any]:
        return {
            "summary": summary,
            "auto_hint": auto_hint,
            "repo_root": str(ctx.repo_root),
            "path": target,
            "scanned": ctx.db_exists,
            "total_count": len(spots),
            "places": [
                {
                    "file_path": spot.file_path,
                    "symbol_id": spot.symbol_id,
                    "risk_level": spot.risk,
                    "break_count": len(spot.scars),
                    "reason": spot.reason,
                    "last_date": spot.last_date,
                }
                for spot in spots[start:end]
            ],
        }

    return fit(build, len(spots), limit=limit, offset=offset)


def run_stdio_server() -> None:
    """Launch the read-only scarfile MCP server over stdio."""
    _configure_stderr_logging()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    run_stdio_server()
