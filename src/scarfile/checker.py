"""Diff checker that matches modified AST symbols against mined scars and pinned rules."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from scarfile.ast_anchor import (
    ancestor_symbol_ids,
    extract_symbols,
    map_line_ranges_to_symbols,
    parse_multi_file_diff,
)
from scarfile.git_miner import (
    get_staged_file,
    get_working_tree_diff,
    resolve_repo_root,
)
from scarfile.store import (
    DEFAULT_DB_RELATIVE_PATH,
    DEFAULT_RULES_RELATIVE_PATH,
    PinnedRule,
    RuleStore,
    ScarStore,
    is_index_outdated,
)


@dataclass(frozen=True)
class FileCheckTarget:
    """Modified file and its AST symbols touched by the active diff."""

    file_path: str
    touched_symbols: tuple[str, ...]
    hunk_count: int


@dataclass(frozen=True)
class CheckWarning:
    """Single warning triggered by a pinned rule or historical invariant."""

    kind: str  # "pinned_rule" or "invariant"
    file_path: str
    symbol_id: str
    matched_via: str
    signal_type: str
    confidence: float
    message: str
    commit_hash: str = ""
    authored_at: str = ""
    rule_id: str = ""


@dataclass(frozen=True)
class CheckResult:
    """Aggregated diff-check result across all modified files."""

    repo_root: Path
    staged: bool
    targets: tuple[FileCheckTarget, ...]
    warnings: tuple[CheckWarning, ...]
    db_path: Path
    db_exists: bool
    rules_exists: bool
    db_outdated: bool = False

    @property
    def has_warnings(self) -> bool:
        """Return True if at least one pinned rule or invariant warning matched."""
        return bool(self.warnings)


def _read_current_source(repo_root: Path, file_path: str, *, staged: bool) -> str | None:
    if staged:
        staged_content = get_staged_file(repo_root, file_path)
        if staged_content is not None:
            return staged_content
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


def check_repository(
    repo_path: str | Path,
    *,
    staged: bool = False,
    db_path: str | Path | None = None,
    rules_path: str | Path | None = None,
) -> CheckResult:
    """Inspect working-tree or staged diff and match touched AST symbols against scars and rules."""
    repo_root = resolve_repo_root(Path(repo_path))
    resolved_db = (
        Path(db_path).expanduser().resolve()
        if db_path is not None
        else repo_root / DEFAULT_DB_RELATIVE_PATH
    )
    resolved_rules = (
        Path(rules_path).expanduser().resolve()
        if rules_path is not None
        else repo_root / DEFAULT_RULES_RELATIVE_PATH
    )

    db_exists = resolved_db.exists()
    rules_exists = resolved_rules.exists()
    db_outdated = is_index_outdated(resolved_db)

    diff_text = get_working_tree_diff(repo_root, staged=staged)
    file_hunks = parse_multi_file_diff(diff_text)
    if not file_hunks:
        return CheckResult(
            repo_root=repo_root,
            staged=staged,
            targets=(),
            warnings=(),
            db_path=resolved_db,
            db_exists=db_exists,
            rules_exists=rules_exists,
            db_outdated=db_outdated,
        )

    all_rules: list[PinnedRule] = RuleStore(resolved_rules).load() if rules_exists else []
    rules_by_file: dict[str, list[PinnedRule]] = {}
    for rule in all_rules:
        rules_by_file.setdefault(rule.file_path, []).append(rule)

    targets: list[FileCheckTarget] = []
    warnings: list[CheckWarning] = []

    store: ScarStore | None = ScarStore(resolved_db) if db_exists else None
    try:
        for file_path in sorted(file_hunks):
            hunk_ranges = file_hunks[file_path]
            source = _read_current_source(repo_root, file_path, staged=staged)

            touched_symbol_ids: list[str] = []
            if source is not None and hunk_ranges:
                symbols = extract_symbols(source, file_path)
                matched = map_line_ranges_to_symbols(symbols, hunk_ranges, source=source)
                touched_symbol_ids = [sym.symbol_id for sym in matched]

            targets.append(
                FileCheckTarget(
                    file_path=file_path,
                    touched_symbols=tuple(touched_symbol_ids),
                    hunk_count=len(hunk_ranges),
                )
            )

            # Match exact touched symbols as well as enclosing ancestor symbols (e.g., class rules).
            match_symbol_set: set[str] = set(touched_symbol_ids)
            for sym_id in touched_symbol_ids:
                match_symbol_set.update(ancestor_symbol_ids(sym_id))

            # 1. Match pinned rules (highest priority).
            for rule in rules_by_file.get(file_path, []):
                if not rule.symbol_id:
                    warnings.append(
                        CheckWarning(
                            kind="pinned_rule",
                            file_path=file_path,
                            symbol_id="",
                            matched_via=file_path,
                            signal_type="pinned",
                            confidence=1.0,
                            message=rule.rule,
                            authored_at=rule.created_at,
                            rule_id=rule.id,
                        )
                    )
                elif rule.symbol_id in match_symbol_set:
                    warnings.append(
                        CheckWarning(
                            kind="pinned_rule",
                            file_path=file_path,
                            symbol_id=rule.symbol_id,
                            matched_via=rule.symbol_id,
                            signal_type="pinned",
                            confidence=1.0,
                            message=rule.rule,
                            authored_at=rule.created_at,
                            rule_id=rule.id,
                        )
                    )

            # 2. Match mined invariants from SQLite store.
            if store is not None:
                details = store.get_invariants_for_file(file_path)
                for detail in details:
                    inv = detail.invariant
                    if not inv.symbol_id:
                        warnings.append(
                            CheckWarning(
                                kind="invariant",
                                file_path=file_path,
                                symbol_id="",
                                matched_via=file_path,
                                signal_type=inv.signal_type,
                                confidence=inv.confidence,
                                message=inv.summary,
                                commit_hash=inv.commit_hash,
                                authored_at=detail.authored_at,
                            )
                        )
                    elif inv.symbol_id in match_symbol_set:
                        warnings.append(
                            CheckWarning(
                                kind="invariant",
                                file_path=file_path,
                                symbol_id=inv.symbol_id,
                                matched_via=inv.symbol_id,
                                signal_type=inv.signal_type,
                                confidence=inv.confidence,
                                message=inv.summary,
                                commit_hash=inv.commit_hash,
                                authored_at=detail.authored_at,
                            )
                        )
    finally:
        if store is not None:
            store.close()

    return CheckResult(
        repo_root=repo_root,
        staged=staged,
        targets=tuple(targets),
        warnings=tuple(warnings),
        db_path=resolved_db,
        db_exists=db_exists,
        rules_exists=rules_exists,
        db_outdated=db_outdated,
    )
