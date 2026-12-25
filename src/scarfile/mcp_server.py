"""Read-only stdio MCP server exposing scarfile invariants, diff risk, and search."""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from scarfile.ast_anchor import (
    DiffHunkRange,
    ancestor_symbol_ids,
    extract_symbols,
    map_line_ranges_to_symbols,
    parse_diff_hunks,
    parse_multi_file_diff,
)
from scarfile.diff_text import header_path, split_lines
from scarfile.git_miner import GitMinerError, resolve_repo_root
from scarfile.store import (
    DEFAULT_DB_RELATIVE_PATH,
    DEFAULT_RULES_RELATIVE_PATH,
    InvariantDetail,
    PinnedRule,
    RuleStore,
    ScarStore,
    canonicalize_symbol_id,
    is_index_outdated,
    normalize_repo_path,
    symbol_matches,
)

logger = logging.getLogger("scarfile.mcp_server")

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

SIGNAL_SEVERITY: dict[str, str] = {
    "pinned": "critical",
    "revert": "high",
    "regression": "high",
    "race_condition": "high",
    "hotfix": "medium",
    "workaround": "medium",
    "hotspot": "medium",
    "bugfix": "low",
}

SEVERITY_RANK: dict[str, int] = {
    "critical": 4,
    "high": 3,
    "medium": 2,
    "low": 1,
    "none": 0,
}

_UNSCANNED_HINT = (
    "Repository has not been scanned yet (.scarfile/scarfile.db not found). "
    "Run 'scarfile scan' in the repository root to index git history."
)

_OUTDATED_HINT = (
    "The index was made by another version of scarfile, so some results may be wrong. "
    "Run 'scarfile scan' in the repository root to rebuild it."
)


@dataclass(frozen=True)
class _RepoContext:
    """Resolved repository paths and store availability (read-only)."""

    repo_root: Path | None
    db_path: Path | None
    rules_path: Path | None
    db_exists: bool
    rules_exists: bool
    db_outdated: bool = False
    error: str | None = None

    @property
    def auto_hint(self) -> str | None:
        if self.error is not None:
            return (
                f"Could not resolve git repository: {self.error}. "
                "Pass a valid git repository path and run 'scarfile scan' to index git history."
            )
        if not self.db_exists:
            return _UNSCANNED_HINT
        if self.db_outdated:
            return _OUTDATED_HINT
        return None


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


def _severity_for_signal(signal_type: str) -> str:
    return SIGNAL_SEVERITY.get(signal_type, "low")


def _resolve_repo_context(repo_path: str) -> _RepoContext:
    """Resolve target git repository and check `.scarfile/` files without creating anything."""
    try:
        repo_root = resolve_repo_root(Path(repo_path))
    except GitMinerError as exc:
        logger.warning("Failed to resolve repo_path=%r: %s", repo_path, exc)
        return _RepoContext(
            repo_root=None,
            db_path=None,
            rules_path=None,
            db_exists=False,
            rules_exists=False,
            error=str(exc),
        )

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


def _normalize_target_file(file_path: str, repo_root: Path | None) -> str:
    candidate = Path(file_path)
    if repo_root is not None and candidate.is_absolute():
        try:
            rel = candidate.resolve().relative_to(repo_root)
            return normalize_repo_path(rel.as_posix())
        except ValueError:
            pass
    return normalize_repo_path(file_path)


def _load_pinned_rules(ctx: _RepoContext) -> list[PinnedRule]:
    if not ctx.rules_exists or ctx.rules_path is None:
        return []
    try:
        return RuleStore(ctx.rules_path).load()
    except (json.JSONDecodeError, TypeError, OSError) as exc:
        logger.warning("Failed to read pinned rules from %s: %s", ctx.rules_path, exc)
        return []


def _serialize_rule(rule: PinnedRule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "file_path": rule.file_path,
        "symbol_id": rule.symbol_id,
        "signal_type": "pinned",
        "severity": _severity_for_signal("pinned"),
        "confidence": 1.0,
        "rule": rule.rule,
        "created_at": rule.created_at,
    }


def _serialize_invariant(detail: InvariantDetail) -> dict[str, Any]:
    inv = detail.invariant
    return {
        "id": inv.id,
        "file_path": inv.file_path,
        "symbol_id": inv.symbol_id,
        "signal_type": inv.signal_type,
        "severity": _severity_for_signal(inv.signal_type),
        "confidence": inv.confidence,
        "summary": inv.summary,
        "commit_hash": inv.commit_hash,
        "commit_subject": detail.commit_subject,
        "author_name": detail.author_name,
        "authored_at": detail.authored_at,
    }


def _symbol_or_ancestor_matches(
    stored_symbol_id: str,
    file_path: str,
    symbol_name: str,
) -> bool:
    if not stored_symbol_id:
        return False
    if symbol_matches(stored_symbol_id, file_path, symbol_name):
        return True
    canonical = canonicalize_symbol_id(file_path, symbol_name)
    return stored_symbol_id in ancestor_symbol_ids(canonical)


def _read_disk_source(repo_root: Path, file_path: str) -> str | None:
    disk_path = repo_root / file_path
    if not disk_path.is_file():
        return None
    try:
        raw = disk_path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw:
        return None
    return raw.decode("utf-8", errors="replace")


def _extract_single_file_diff_path(diff_text: str) -> tuple[str | None, bool]:
    """Fallback header extraction for unified diffs without a `diff --git` preamble."""
    old_path: str | None = None
    for line in split_lines(diff_text):
        if line.startswith("--- "):
            old_path = header_path(line)
        elif line.startswith("+++ "):
            new_path = header_path(line)
            path = new_path or old_path
            return (normalize_repo_path(path) if path else None), new_path is None
    return (normalize_repo_path(old_path) if old_path else None), False


def _parse_unified_diff(diff_text: str) -> dict[str, list[DiffHunkRange]]:
    """Parse a multi-file or single-file unified diff using `ast_anchor`."""
    file_hunks = parse_multi_file_diff(diff_text)
    if file_hunks or not diff_text.strip():
        return file_hunks

    target_path, is_deleted = _extract_single_file_diff_path(diff_text)
    if not target_path:
        return {}
    if is_deleted:
        return {target_path: []}
    return {target_path: parse_diff_hunks(diff_text)}


def _match_pinned_rules_for_query(
    rules: list[PinnedRule],
    query: str,
    limit: int,
) -> list[PinnedRule]:
    tokens = [
        tok.rstrip("*").lower()
        for tok in query.split()
        if tok.rstrip("*").strip()
    ]
    if not tokens or limit <= 0:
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
    return [item[2] for item in scored[:limit]]


mcp = MCPServer(
    name="scarfile",
    instructions=(
        "Local read-only repository memory of historical bugfixes, reverts, race conditions, "
        "workarounds, and human-pinned invariant rules. Always call check_symbol_invariants "
        "before editing or refactoring fragile functions, call check_diff_risk before finalizing "
        "a patch, and use search_repo_scars to search past incidents."
    ),
    log_level="WARNING",
)


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def check_symbol_invariants(
    file_path: str,
    symbol_name: str | None = None,
    repo_path: str = ".",
) -> dict[str, Any]:
    """Inspect historical bugfix scars and pinned invariant rules for a file or AST symbol.

    Call this tool BEFORE editing or refactoring fragile functions, methods, or classes
    to learn what regressions, reverts, race conditions, or workarounds previously happened
    there and which human-authored rules must be preserved.

    Args:
        file_path: Repo-relative (or absolute) path to the file, or `<file>::<symbol>`.
        symbol_name: Optional function, class, method name, qualname, or symbol_id to filter by.
        repo_path: Path to the target git repository (defaults to current working directory).
    """
    ctx = _resolve_repo_context(repo_path)

    raw_file = file_path
    effective_symbol = symbol_name.strip() if symbol_name and symbol_name.strip() else None
    if "::" in raw_file and effective_symbol is None:
        raw_file, sym_part = raw_file.split("::", 1)
        effective_symbol = sym_part.strip() or None

    norm_file = _normalize_target_file(raw_file, ctx.repo_root)

    if ctx.repo_root is None:
        return {
            "repo_root": None,
            "file_path": norm_file,
            "symbol_name": effective_symbol,
            "scanned": False,
            "has_rules": False,
            "total_count": 0,
            "pinned_rules": [],
            "invariants": [],
            "auto_hint": ctx.auto_hint,
        }

    all_file_rules = [r for r in _load_pinned_rules(ctx) if r.file_path == norm_file]
    if effective_symbol is not None:
        matched_rules = [
            r
            for r in all_file_rules
            if _symbol_or_ancestor_matches(r.symbol_id, norm_file, effective_symbol)
        ]
    else:
        matched_rules = all_file_rules

    matched_invariants: list[InvariantDetail] = []
    auto_hint = ctx.auto_hint
    if ctx.db_exists and ctx.db_path is not None:
        try:
            with ScarStore(ctx.db_path) as store:
                file_details = store.get_invariants_for_file(norm_file)
            if effective_symbol is not None:
                matched_invariants = [
                    d
                    for d in file_details
                    if _symbol_or_ancestor_matches(
                        d.invariant.symbol_id, norm_file, effective_symbol
                    )
                ]
            else:
                matched_invariants = file_details
        except sqlite3.Error as exc:
            logger.warning("Failed to query scarfile DB %s: %s", ctx.db_path, exc)
            auto_hint = (
                f"Failed to read {ctx.db_path}: {exc}. "
                "Try re-running 'scarfile scan --reset'."
            )

    serialized_rules = [_serialize_rule(r) for r in matched_rules]
    serialized_invariants = [_serialize_invariant(d) for d in matched_invariants]

    return {
        "repo_root": str(ctx.repo_root),
        "file_path": norm_file,
        "symbol_name": effective_symbol,
        "scanned": ctx.db_exists,
        "has_rules": ctx.rules_exists,
        "total_count": len(serialized_rules) + len(serialized_invariants),
        "pinned_rules": serialized_rules,
        "invariants": serialized_invariants,
        "auto_hint": auto_hint,
    }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def check_diff_risk(
    diff_text: str,
    repo_path: str = ".",
) -> dict[str, Any]:
    """Analyze a unified git diff against AST-anchored scars and pinned invariant rules.

    Call this tool before committing or finalizing changes to verify whether your diff
    modifies any fragile symbols or files with historical regressions, reverts, or pinned
    rules. Warnings are returned sorted from highest severity and confidence to lowest.

    Args:
        diff_text: Unified diff text (e.g. output of `git diff` or a proposed patch).
        repo_path: Path to the target git repository (defaults to current working directory).
    """
    ctx = _resolve_repo_context(repo_path)
    if ctx.repo_root is None:
        return {
            "repo_root": None,
            "scanned": False,
            "has_rules": False,
            "risk_level": "none",
            "modified_files": [],
            "warning_count": 0,
            "warnings": [],
            "auto_hint": ctx.auto_hint,
        }

    file_hunks = _parse_unified_diff(diff_text)
    if not file_hunks:
        return {
            "repo_root": str(ctx.repo_root),
            "scanned": ctx.db_exists,
            "has_rules": ctx.rules_exists,
            "risk_level": "none",
            "modified_files": [],
            "warning_count": 0,
            "warnings": [],
            "auto_hint": ctx.auto_hint,
        }

    rules_by_file: dict[str, list[PinnedRule]] = {}
    for rule in _load_pinned_rules(ctx):
        rules_by_file.setdefault(rule.file_path, []).append(rule)

    modified_files: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    auto_hint = ctx.auto_hint

    store: ScarStore | None = None
    if ctx.db_exists and ctx.db_path is not None:
        try:
            store = ScarStore(ctx.db_path)
        except sqlite3.Error as exc:
            logger.warning("Failed to open scarfile DB %s: %s", ctx.db_path, exc)
            auto_hint = (
                f"Failed to read {ctx.db_path}: {exc}. "
                "Try re-running 'scarfile scan --reset'."
            )

    try:
        for file_path in sorted(file_hunks):
            hunk_ranges = file_hunks[file_path]
            source = _read_disk_source(ctx.repo_root, file_path)

            touched_symbol_ids: list[str] = []
            if source is not None and hunk_ranges:
                symbols = extract_symbols(source, file_path)
                matched = map_line_ranges_to_symbols(symbols, hunk_ranges, source=source)
                touched_symbol_ids = [sym.symbol_id for sym in matched]

            modified_files.append(
                {
                    "file_path": file_path,
                    "touched_symbols": touched_symbol_ids,
                    "hunk_count": len(hunk_ranges),
                }
            )

            match_symbol_set: set[str] = set(touched_symbol_ids)
            for sym_id in touched_symbol_ids:
                match_symbol_set.update(ancestor_symbol_ids(sym_id))

            for rule in rules_by_file.get(file_path, []):
                if not rule.symbol_id or rule.symbol_id in match_symbol_set:
                    warnings.append(
                        {
                            "kind": "pinned_rule",
                            "severity": _severity_for_signal("pinned"),
                            "signal_type": "pinned",
                            "confidence": 1.0,
                            "file_path": file_path,
                            "symbol_id": rule.symbol_id,
                            "matched_via": rule.symbol_id or file_path,
                            "message": rule.rule,
                            "rule_id": rule.id,
                            "commit_hash": "",
                            "authored_at": rule.created_at,
                        }
                    )

            if store is not None:
                try:
                    details = store.get_invariants_for_file(file_path)
                except sqlite3.Error as exc:
                    logger.warning("Failed querying invariants for %s: %s", file_path, exc)
                    details = []
                for detail in details:
                    inv = detail.invariant
                    if not inv.symbol_id or inv.symbol_id in match_symbol_set:
                        warnings.append(
                            {
                                "kind": "invariant",
                                "severity": _severity_for_signal(inv.signal_type),
                                "signal_type": inv.signal_type,
                                "confidence": inv.confidence,
                                "file_path": file_path,
                                "symbol_id": inv.symbol_id,
                                "matched_via": inv.symbol_id or file_path,
                                "message": inv.summary,
                                "rule_id": "",
                                "commit_hash": inv.commit_hash,
                                "authored_at": detail.authored_at,
                            }
                        )
    finally:
        if store is not None:
            store.close()

    warnings.sort(
        key=lambda w: (
            -SEVERITY_RANK.get(w["severity"], 0),
            -float(w["confidence"]),
            0 if w["symbol_id"] else 1,
            w["file_path"],
            w["symbol_id"],
            w["message"],
        )
    )

    highest_severity = warnings[0]["severity"] if warnings else "none"

    return {
        "repo_root": str(ctx.repo_root),
        "scanned": ctx.db_exists,
        "has_rules": ctx.rules_exists,
        "risk_level": highest_severity,
        "modified_files": modified_files,
        "warning_count": len(warnings),
        "warnings": warnings,
        "auto_hint": auto_hint,
    }


@mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
def search_repo_scars(
    query: str,
    limit: int = 10,
    repo_path: str = ".",
) -> dict[str, Any]:
    """Search mined git-history scars (FTS5) and pinned invariant rules across a repository.

    Use this tool to find past bugfixes, reverts, race conditions, issue references, or
    pinned rules related to a concept, error message, subsystem, or symbol name.

    Args:
        query: Free-text search query (supports prefix terms ending with `*`).
        limit: Maximum number of mined invariants (and pinned rules) to return (default 10).
        repo_path: Path to the target git repository (defaults to current working directory).
    """
    ctx = _resolve_repo_context(repo_path)
    clamped_limit = max(0, min(int(limit), 100))
    cleaned_query = query.strip()

    if ctx.repo_root is None:
        return {
            "repo_root": None,
            "query": cleaned_query,
            "limit": clamped_limit,
            "scanned": False,
            "has_rules": False,
            "total_count": 0,
            "pinned_rules": [],
            "invariants": [],
            "auto_hint": ctx.auto_hint,
        }

    if not cleaned_query or clamped_limit == 0:
        return {
            "repo_root": str(ctx.repo_root),
            "query": cleaned_query,
            "limit": clamped_limit,
            "scanned": ctx.db_exists,
            "has_rules": ctx.rules_exists,
            "total_count": 0,
            "pinned_rules": [],
            "invariants": [],
            "auto_hint": ctx.auto_hint,
        }

    matched_rules = _match_pinned_rules_for_query(
        _load_pinned_rules(ctx),
        cleaned_query,
        clamped_limit,
    )

    matched_invariants: list[InvariantDetail] = []
    auto_hint = ctx.auto_hint
    if ctx.db_exists and ctx.db_path is not None:
        try:
            with ScarStore(ctx.db_path) as store:
                matched_invariants = store.search_invariants(
                    cleaned_query,
                    limit=clamped_limit,
                )
        except sqlite3.Error as exc:
            logger.warning("Failed FTS5 search in %s: %s", ctx.db_path, exc)
            auto_hint = (
                f"Failed to search {ctx.db_path}: {exc}. "
                "Try re-running 'scarfile scan --reset'."
            )

    serialized_rules = [_serialize_rule(r) for r in matched_rules]
    serialized_invariants = [_serialize_invariant(d) for d in matched_invariants]

    return {
        "repo_root": str(ctx.repo_root),
        "query": cleaned_query,
        "limit": clamped_limit,
        "scanned": ctx.db_exists,
        "has_rules": ctx.rules_exists,
        "total_count": len(serialized_rules) + len(serialized_invariants),
        "pinned_rules": serialized_rules,
        "invariants": serialized_invariants,
        "auto_hint": auto_hint,
    }


def run_stdio_server() -> None:
    """Launch the read-only scarfile MCP server over stdio."""
    _configure_stderr_logging()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    run_stdio_server()
