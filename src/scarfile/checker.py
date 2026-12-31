"""Diff checker that matches modified AST symbols against mined scars and pinned rules."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from scarfile.ast_anchor import (
    DiffHunkRange,
    extract_symbols,
    is_every_symbol_known,
    map_line_ranges_to_symbols,
    parse_diff_hunks,
    parse_multi_file_diff,
)
from scarfile.diff_text import header_path, split_files, split_lines
from scarfile.git_miner import (
    find_branch_start,
    get_branch_diff,
    get_file_at_commit,
    get_staged_file,
    get_working_tree_diff,
    is_in_git,
    list_commits_after,
    resolve_repo_root,
)
from scarfile.pinned_rules import follow_renames, moved_symbol_id
from scarfile.ranking import (
    DEFAULT_HALF_LIFE_DAYS,
    SEVERITY_RANK,
    FragileSpot,
    rank_scars,
    rank_spots,
    severity_of,
)
from scarfile.reviews import DEFAULT_REVIEWS_RELATIVE_PATH, ReviewStore, fingerprint
from scarfile.store import (
    DEFAULT_DB_RELATIVE_PATH,
    DEFAULT_RULES_RELATIVE_PATH,
    InvariantDetail,
    PinnedRule,
    RuleStore,
    ScarStore,
    is_index_outdated,
    normalize_repo_path,
)
from scarfile.symbol_names import TouchedSymbols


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
    # The first changed line that this is about, and the last one of that block. None for a deleted file.
    line: int | None = None
    end_line: int | None = None

    @property
    def severity(self) -> str:
        """Return "critical" for pinned rules, or how serious the scar is."""
        return severity_of(self.signal_type)


@dataclass(frozen=True)
class CheckResult:
    """Aggregated diff-check result across all modified files."""

    repo_root: Path
    staged: bool
    base: str | None
    targets: tuple[FileCheckTarget, ...]
    warnings: tuple[CheckWarning, ...]
    db_path: Path
    db_exists: bool
    rules_exists: bool
    db_outdated: bool = False
    # Pinned rules that can't apply to anything, because their file or symbol is gone.
    orphaned_rules: tuple[PinnedRule, ...] = ()
    # Scars the change touches, but someone has reviewed for exactly this version of the code.
    reviewed: tuple[CheckWarning, ...] = ()
    # The scars behind the warnings, grouped by place, most fragile first.
    spots: tuple[FragileSpot, ...] = ()

    @property
    def risk(self) -> str | None:
        """Return the risk of the most fragile place, as in `explain`, or None if nothing broke."""
        return self.spots[0].risk if self.spots else None

    @property
    def has_warnings(self) -> bool:
        """Return True if at least one pinned rule or invariant warning matched."""
        return bool(self.warnings)

    def blocking(self, min_severity: str = "low") -> tuple[CheckWarning, ...]:
        """Return the warnings that are at least this serious."""
        lowest = SEVERITY_RANK[min_severity]
        return tuple(item for item in self.warnings if SEVERITY_RANK[item.severity] >= lowest)


def read_current_source(repo_root: Path, file_path: str, *, staged: bool = False) -> str | None:
    """Return a file's text from the index or the disk, or None if it's missing or binary."""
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


def _is_orphaned(rule: PinnedRule, source: str | None) -> bool:
    """Return True if a rule's symbol isn't in its file any more."""
    if not rule.symbol_id or source is None or not is_every_symbol_known(source, rule.file_path):
        return False
    symbols = TouchedSymbols(symbol.symbol_id for symbol in extract_symbols(source, rule.file_path))
    return not symbols.is_covered_by(rule.symbol_id)


class _ChangedFile:
    """One file of the change, with the symbols each block of changed lines touches."""

    def __init__(
        self, file_path: str, hunk_ranges: Sequence[DiffHunkRange], source: str | None
    ) -> None:
        self.source = source
        symbols = extract_symbols(source, file_path) if source is not None and hunk_ranges else []
        self._hunks = [
            (hunk, map_line_ranges_to_symbols(symbols, [hunk], source=source))
            for hunk in hunk_ranges
        ]
        ids = (symbol.symbol_id for _, touched in self._hunks for symbol in touched)
        self.symbol_ids = tuple(dict.fromkeys(ids))
        self._touched = TouchedSymbols(self.symbol_ids)

    def is_covered_by(self, symbol_id: str) -> bool:
        """Return True if a scar or rule for this symbol applies to the change."""
        return self._touched.is_covered_by(symbol_id)

    def lines_of(self, symbol_id: str) -> tuple[int, int] | tuple[None, None]:
        """Return the first block of changed lines that a scar or rule for this symbol is about."""
        for hunk, touched in self._hunks:
            if not symbol_id:
                return hunk.start_line, hunk.end_line
            for symbol in touched:
                if TouchedSymbols([symbol.symbol_id]).is_covered_by(symbol_id):
                    return (
                        max(hunk.start_line, symbol.start_line),
                        min(hunk.end_line, symbol.end_line),
                    )
        return None, None


def _moved_scar(detail: InvariantDetail, file_path: str) -> InvariantDetail:
    """Return a scar as if its file always had this name."""
    symbol_id = moved_symbol_id(detail.invariant.symbol_id, file_path)
    return replace(
        detail, invariant=replace(detail.invariant, file_path=file_path, symbol_id=symbol_id)
    )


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


def parse_unified_diff(diff_text: str) -> dict[str, list[DiffHunkRange]]:
    """Parse a multi-file or single-file unified diff."""
    file_hunks = parse_multi_file_diff(diff_text)
    if file_hunks or not diff_text.strip():
        return file_hunks

    target_path, is_deleted = _extract_single_file_diff_path(diff_text)
    if not target_path:
        return {}
    if is_deleted:
        return {target_path: []}
    return {target_path: parse_diff_hunks(diff_text)}


def check_repository(
    repo_path: str | Path,
    *,
    staged: bool = False,
    base: str | None = None,
    diff_text: str | None = None,
    db_path: str | Path | None = None,
    rules_path: str | Path | None = None,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
) -> CheckResult:
    """Inspect a diff and match touched AST symbols against scars and rules.

    The diff has the unstaged changes, the staged ones, or with `base` the commits of this branch.
    `diff_text` is checked instead of the unstaged changes.
    """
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

    own_commits: set[str] = set()
    if base is not None:
        branch_start = find_branch_start(repo_root, base)
        diff_text = get_branch_diff(repo_root, branch_start)
        own_commits = list_commits_after(repo_root, branch_start)
    elif diff_text is None:
        diff_text = get_working_tree_diff(repo_root, staged=staged)
    file_hunks = parse_unified_diff(diff_text)
    targets: list[FileCheckTarget] = []
    warnings: list[CheckWarning] = []
    details: list[InvariantDetail] = []
    changed_files: dict[str, _ChangedFile] = {}

    store: ScarStore | None = ScarStore(resolved_db) if db_exists else None

    def read_source(path: str) -> str | None:
        if base is not None:
            return get_file_at_commit(repo_root, "HEAD", path)
        return read_current_source(repo_root, path, staged=staged)

    def exists(path: str) -> bool:
        if base is not None or staged:
            return is_in_git(repo_root, path, "HEAD" if base is not None else "")
        return (repo_root / path).exists()

    renamed = {file.old_path: file.path for file in split_files(diff_text) if file.old_path}
    old_paths = {new: old for old, new in renamed.items()}

    def current_path(path: str) -> str:
        path = store.find_moved_file(path, exists) if store is not None else path
        return renamed.get(path, path)

    try:
        rules_by_file: dict[str, list[PinnedRule]] = {}
        orphaned_rules: list[PinnedRule] = []
        for rule in follow_renames(RuleStore(resolved_rules).load(), current_path):
            rules_by_file.setdefault(rule.file_path, []).append(rule)
            if not exists(rule.file_path) or _is_orphaned(rule, read_source(rule.file_path)):
                orphaned_rules.append(rule)

        reviews = {
            (review.commit_hash, path, moved_symbol_id(review.symbol_id, path)): review.fingerprint
            for review in ReviewStore(repo_root / DEFAULT_REVIEWS_RELATIVE_PATH).load()
            for path in [current_path(review.file_path)]
        }

        for file_path in sorted(file_hunks):
            changed = _ChangedFile(file_path, file_hunks[file_path], read_source(file_path))
            changed_files[file_path] = changed
            targets.append(
                FileCheckTarget(
                    file_path=file_path,
                    touched_symbols=changed.symbol_ids,
                    hunk_count=len(file_hunks[file_path]),
                )
            )

            # Pinned rules come before anything from git history.
            for rule in rules_by_file.get(file_path, []):
                if changed.is_covered_by(rule.symbol_id):
                    line, end_line = changed.lines_of(rule.symbol_id)
                    warnings.append(
                        CheckWarning(
                            kind="pinned_rule",
                            file_path=file_path,
                            symbol_id=rule.symbol_id,
                            matched_via=rule.symbol_id or file_path,
                            signal_type="pinned",
                            confidence=1.0,
                            message=rule.rule,
                            authored_at=rule.created_at,
                            rule_id=rule.id,
                            line=line,
                            end_line=end_line,
                        )
                    )

            if store is not None:
                details.extend(store.get_invariants_for_file(file_path))
                if file_path in old_paths:
                    details.extend(
                        _moved_scar(detail, file_path)
                        for detail in store.get_invariants_for_file(old_paths[file_path])
                    )
    finally:
        if store is not None:
            store.close()

    reviewed: list[CheckWarning] = []
    open_scars: list[InvariantDetail] = []
    for scar in rank_scars(details, half_life_days=half_life_days):
        inv = scar.detail.invariant
        # A fix on this branch is part of the change, not something the change could break.
        if inv.commit_hash in own_commits:
            continue
        changed = changed_files[inv.file_path]
        if not changed.is_covered_by(inv.symbol_id):
            continue
        line, end_line = changed.lines_of(inv.symbol_id)
        review = reviews.get((inv.commit_hash, inv.file_path, inv.symbol_id))
        is_reviewed = (
            review is not None
            and changed.source is not None
            and review == fingerprint(changed.source, inv.file_path, inv.symbol_id)
        )
        if not is_reviewed:
            open_scars.append(scar.detail)
        (reviewed if is_reviewed else warnings).append(
            CheckWarning(
                kind="invariant",
                file_path=inv.file_path,
                symbol_id=inv.symbol_id,
                matched_via=inv.symbol_id or inv.file_path,
                signal_type=inv.signal_type,
                confidence=inv.confidence,
                message=inv.summary,
                commit_hash=inv.commit_hash,
                authored_at=scar.detail.authored_at,
                line=line,
                end_line=end_line,
            )
        )

    return CheckResult(
        repo_root=repo_root,
        staged=staged,
        base=base,
        targets=tuple(targets),
        warnings=tuple(warnings),
        db_path=resolved_db,
        db_exists=db_exists,
        rules_exists=rules_exists,
        db_outdated=db_outdated,
        orphaned_rules=tuple(orphaned_rules),
        reviewed=tuple(reviewed),
        spots=tuple(rank_spots(open_scars, half_life_days=half_life_days)),
    )
