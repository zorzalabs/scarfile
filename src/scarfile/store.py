"""SQLite persistence layer and JSON pinned-rules store for scarfile."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from scarfile.symbol_names import ancestor_symbol_ids, is_same_symbol

DEFAULT_DB_RELATIVE_PATH = Path(".scarfile") / "scarfile.db"
DEFAULT_RULES_RELATIVE_PATH = Path(".scarfile") / "rules.json"

# Raise this whenever a scan would record something different for the same history. That is also what
# migrates an index: everything in it comes from git, so the next scan reads it all again.
INDEX_VERSION = 5

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS commits (
    commit_hash TEXT PRIMARY KEY,
    author_name TEXT NOT NULL,
    author_email TEXT NOT NULL,
    authored_at TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    is_merge INTEGER NOT NULL DEFAULT 0,
    files_changed TEXT NOT NULL DEFAULT '[]',
    scanned_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invariants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol_id TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL,
    commit_hash TEXT NOT NULL,
    signal_type TEXT NOT NULL,
    confidence REAL NOT NULL,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (commit_hash) REFERENCES commits(commit_hash) ON DELETE CASCADE,
    UNIQUE (symbol_id, file_path, commit_hash, signal_type)
);

CREATE TABLE IF NOT EXISTS renames (
    old_path TEXT PRIMARY KEY,
    new_path TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS anchors (
    commit_hash TEXT NOT NULL,
    parents TEXT NOT NULL,
    old_path TEXT NOT NULL,
    file_path TEXT NOT NULL,
    symbol_ids TEXT NOT NULL,
    is_generated INTEGER NOT NULL,
    PRIMARY KEY (commit_hash, parents, old_path, file_path)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_invariants_file_path ON invariants(file_path);
CREATE INDEX IF NOT EXISTS idx_invariants_commit_hash ON invariants(commit_hash);
CREATE INDEX IF NOT EXISTS idx_invariants_signal_type ON invariants(signal_type);
CREATE INDEX IF NOT EXISTS idx_invariants_symbol_id ON invariants(symbol_id);

CREATE VIRTUAL TABLE IF NOT EXISTS invariants_fts USING fts5(
    symbol_id,
    file_path,
    signal_type,
    summary,
    content='invariants',
    content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS invariants_ai AFTER INSERT ON invariants BEGIN
    INSERT INTO invariants_fts(rowid, symbol_id, file_path, signal_type, summary)
    VALUES (new.id, new.symbol_id, new.file_path, new.signal_type, new.summary);
END;

CREATE TRIGGER IF NOT EXISTS invariants_ad AFTER DELETE ON invariants BEGIN
    INSERT INTO invariants_fts(invariants_fts, rowid, symbol_id, file_path, signal_type, summary)
    VALUES ('delete', old.id, old.symbol_id, old.file_path, old.signal_type, old.summary);
END;

CREATE TRIGGER IF NOT EXISTS invariants_au AFTER UPDATE ON invariants BEGIN
    INSERT INTO invariants_fts(invariants_fts, rowid, symbol_id, file_path, signal_type, summary)
    VALUES ('delete', old.id, old.symbol_id, old.file_path, old.signal_type, old.summary);
    INSERT INTO invariants_fts(rowid, symbol_id, file_path, signal_type, summary)
    VALUES (new.id, new.symbol_id, new.file_path, new.signal_type, new.summary);
END;
"""


class BrokenFileError(ValueError):
    """Raised when a JSON file in `.scarfile/` can't be read."""


def describe_index_error(error: sqlite3.Error) -> str:
    """Say what to do about an index that SQLite can't use."""
    if isinstance(error, sqlite3.OperationalError):
        return f"Can't use the index: {error}. Another scarfile may be using it, so try again."
    return f"The index is damaged: {error}. Delete .scarfile/scarfile.db and run `scarfile scan`."


def load_json_list(path: Path) -> list[dict[str, object]]:
    """Read a JSON list of objects. A missing or empty file counts as an empty list."""
    if not path.exists():
        return []
    try:
        raw = path.read_text(encoding="utf-8").strip()
        payload = json.loads(raw) if raw else []
    except json.JSONDecodeError as exc:
        if any(line.startswith("<<<<<<< ") for line in raw.splitlines()):
            raise BrokenFileError(f"{path} has an unresolved merge conflict.") from exc
        raise BrokenFileError(f"{path} is not valid JSON: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise BrokenFileError(f"{path} is not valid UTF-8: {exc}") from exc
    if not isinstance(payload, list):
        raise BrokenFileError(f"{path} has to contain a JSON list.")
    return [item for item in payload if isinstance(item, dict)]


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def is_index_outdated(db_path: Path) -> bool:
    """Return True if another version of scarfile wrote this index, so it needs a new scan."""
    if not db_path.is_file():
        return False
    try:
        with closing(sqlite3.connect(db_path)) as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error:
        return False
    return version != INDEX_VERSION


def normalize_repo_path(path: str) -> str:
    """Normalize a repository-relative file path to POSIX style."""
    normalized = path.replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def _without_spaces(symbol: str) -> str:
    """Accept `add(int, int)` for the overload stored as `add(int,int)`."""
    return re.sub(r",\s+", ",", symbol)


def canonicalize_symbol_id(file_path: str, symbol: str) -> str:
    """Build a canonical `<file_path>::<symbol>` identifier."""
    norm_file = normalize_repo_path(file_path)
    cleaned = _without_spaces(symbol.strip())
    if not cleaned:
        return ""
    if "::" in cleaned:
        sym_file, sym_name = cleaned.split("::", 1)
        sym_name = sym_name.strip()
        if not sym_name:
            return ""
        return f"{normalize_repo_path(sym_file)}::{sym_name}"
    return f"{norm_file}::{cleaned}"


def symbol_matches(stored_symbol_id: str, file_path: str, symbol_filter: str) -> bool:
    """Return True if `stored_symbol_id` matches a symbol name, qualname, or full symbol_id."""
    if not stored_symbol_id:
        return False
    cleaned = symbol_filter.strip()
    if not cleaned:
        return False
    canonical = canonicalize_symbol_id(file_path, cleaned)
    if is_same_symbol(stored_symbol_id, canonical):
        return True
    if "::" not in cleaned and "." not in cleaned and "::" in stored_symbol_id:
        file_part, qualname = stored_symbol_id.split("::", 1)
        # The last part is enough: "next" finds "Walk.next".
        last = f"{file_part}::{qualname.rsplit('.', 1)[-1]}"
        return is_same_symbol(last, f"{file_part}::{_without_spaces(cleaned)}")
    return False


def is_part_of(stored_symbol_id: str, file_path: str, symbol_filter: str) -> bool:
    """Return True for the symbol itself and everything inside it, such as the methods of a class."""
    return any(
        symbol_matches(symbol_id, file_path, symbol_filter)
        for symbol_id in (stored_symbol_id, *ancestor_symbol_ids(stored_symbol_id))
    )


def _build_fts_query(query: str) -> str:
    """Convert a user search string into a safe FTS5 MATCH expression."""
    tokens: list[str] = []
    for raw_token in query.split():
        token = raw_token.strip()
        if not token:
            continue
        is_prefix = token.endswith("*") and len(token) > 1
        core = token[:-1] if is_prefix else token
        escaped = core.replace('"', '""')
        if is_prefix:
            tokens.append(f'"{escaped}"*')
        else:
            tokens.append(f'"{escaped}"')
    return " ".join(tokens)


@dataclass(frozen=True)
class CommitRecord:
    """Persisted git commit metadata."""

    commit_hash: str
    author_name: str
    author_email: str
    authored_at: str
    subject: str
    body: str = ""
    is_merge: bool = False
    files_changed: tuple[str, ...] = ()
    scanned_at: str = ""


@dataclass(frozen=True)
class AnchorRecord:
    """The symbols a commit changed in one file, kept so that the next scan needn't look again."""

    commit_hash: str
    # As git shows them, separated by spaces. At the edge of a shallow clone, they are missing.
    parents: str
    # The file's name in that commit, and the one it has now.
    old_path: str
    file_path: str
    symbol_ids: tuple[str, ...] = ()
    is_generated: bool = False


@dataclass(frozen=True)
class InvariantRecord:
    """Persisted fragility/regression invariant."""

    file_path: str
    commit_hash: str
    signal_type: str
    confidence: float
    summary: str
    symbol_id: str = ""
    created_at: str = ""
    id: int | None = None


@dataclass(frozen=True)
class InvariantDetail:
    """Invariant joined with commit context for display and queries."""

    invariant: InvariantRecord
    commit_subject: str
    author_name: str
    authored_at: str
    # How many symbols and files got a scar from the same commit.
    commit_spread: int = 1


@dataclass(frozen=True)
class StoreStats:
    """Aggregate metrics for a scarfile database."""

    commit_count: int
    invariant_count: int
    file_count: int
    signal_counts: dict[str, int]


@dataclass(frozen=True)
class PinnedRule:
    """Human-authored pinned invariant rule stored in `.scarfile/rules.json`."""

    id: str
    symbol_id: str
    file_path: str
    rule: str
    created_at: str

    def to_dict(self) -> dict[str, str]:
        """Serialize to the canonical git-tracked JSON object schema."""
        return {
            "id": self.id,
            "symbol_id": self.symbol_id,
            "file_path": self.file_path,
            "rule": self.rule,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> PinnedRule:
        """Deserialize a rule record from JSON."""
        file_path = normalize_repo_path(str(data.get("file_path", "")))
        raw_symbol_id = str(data.get("symbol_id", "") or "").strip()
        symbol_id = (
            canonicalize_symbol_id(file_path, raw_symbol_id)
            if raw_symbol_id
            else ""
        )
        return cls(
            id=str(data.get("id", "")),
            symbol_id=symbol_id,
            file_path=file_path,
            rule=str(data.get("rule", "")),
            created_at=str(data.get("created_at", "")),
        )


class RuleStore:
    """JSON-backed persistence for human-authored pinned rules in `.scarfile/rules.json`."""

    def __init__(self, rules_path: str | Path) -> None:
        self.rules_path = Path(rules_path)

    def load(self) -> list[PinnedRule]:
        """Load all pinned rules from disk; returns an empty list if the file does not exist."""
        return [PinnedRule.from_dict(item) for item in load_json_list(self.rules_path)]

    def save(self, rules: Sequence[PinnedRule]) -> None:
        """Persist pinned rules as clean, deterministic git-trackable JSON."""
        self.rules_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps([r.to_dict() for r in rules], indent=2) + "\n"
        self.rules_path.write_text(serialized, encoding="utf-8", newline="\n")

    def add_rule(
        self,
        *,
        file_path: str,
        rule: str,
        symbol_id: str = "",
        rule_id: str | None = None,
        created_at: str | None = None,
    ) -> PinnedRule:
        """Add (or deduplicate) a pinned rule and save to `.scarfile/rules.json`."""
        norm_file = normalize_repo_path(file_path)
        norm_symbol = canonicalize_symbol_id(norm_file, symbol_id) if symbol_id else ""
        cleaned_rule = rule.strip()
        if not norm_file:
            raise ValueError("file_path must not be empty")
        if not cleaned_rule:
            raise ValueError("rule must not be empty")

        existing = self.load()
        for item in existing:
            if (
                item.file_path == norm_file
                and item.symbol_id == norm_symbol
                and item.rule == cleaned_rule
            ):
                return item

        record = PinnedRule(
            id=rule_id or uuid.uuid4().hex[:12],
            symbol_id=norm_symbol,
            file_path=norm_file,
            rule=cleaned_rule,
            created_at=created_at or _utc_now_iso(),
        )
        existing.append(record)
        self.save(existing)
        return record

    def get_rules_for_file(
        self,
        file_path: str,
        *,
        symbol: str | None = None,
    ) -> list[PinnedRule]:
        """Return pinned rules for a file, optionally filtered to a single symbol."""
        norm_file = normalize_repo_path(file_path)
        rules = [r for r in self.load() if r.file_path == norm_file]
        if symbol is not None:
            rules = [r for r in rules if symbol_matches(r.symbol_id, norm_file, symbol)]
        return rules

    def remove_rule(self, rule_id: str) -> bool:
        """Remove a pinned rule by ID. Returns True if a rule was removed."""
        existing = self.load()
        remaining = [r for r in existing if r.id != rule_id]
        if len(remaining) == len(existing):
            return False
        self.save(remaining)
        return True


class ScarStore:
    """Local SQLite store for commits, invariants, and FTS5 search."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path_str = str(db_path)
        self.db_path = Path(db_path) if self._db_path_str != ":memory:" else None
        if self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path_str)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        if self._db_path_str != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL;")
        self.init_schema()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    def init_schema(self) -> None:
        """Create tables, indexes, FTS5 virtual table, and sync triggers."""
        is_new = self._conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None
        with self._conn:
            self._conn.executescript(SCHEMA_SQL)
            if is_new:
                self._mark_up_to_date()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Write everything in the `with` block at once, or nothing if it doesn't get to the end."""
        if self._conn.in_transaction:
            # Part of a larger one, which decides.
            yield
            return
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            yield

    def clear(self) -> None:
        """Remove all stored invariants and commits."""
        with self.transaction():
            self._conn.execute("DELETE FROM invariants;")
            self._conn.execute("DELETE FROM commits;")
            self._conn.execute("DELETE FROM renames;")
            self._conn.execute("DELETE FROM anchors;")
            self._mark_up_to_date()

    def _mark_up_to_date(self) -> None:
        self._conn.execute(f"PRAGMA user_version = {INDEX_VERSION}")

    def upsert_commits(self, commits: Iterable[CommitRecord]) -> int:
        """Insert or update commit records in bulk."""
        now = _utc_now_iso()
        rows = [
            (
                commit.commit_hash,
                commit.author_name,
                commit.author_email,
                commit.authored_at,
                commit.subject,
                commit.body,
                1 if commit.is_merge else 0,
                json.dumps([normalize_repo_path(p) for p in commit.files_changed]),
                commit.scanned_at or now,
            )
            for commit in commits
        ]
        if not rows:
            return 0
        with self.transaction():
            self._conn.executemany(
                """
                INSERT INTO commits (
                    commit_hash,
                    author_name,
                    author_email,
                    authored_at,
                    subject,
                    body,
                    is_merge,
                    files_changed,
                    scanned_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(commit_hash) DO UPDATE SET
                    author_name = excluded.author_name,
                    author_email = excluded.author_email,
                    authored_at = excluded.authored_at,
                    subject = excluded.subject,
                    body = excluded.body,
                    is_merge = excluded.is_merge,
                    files_changed = excluded.files_changed,
                    scanned_at = excluded.scanned_at
                """,
                rows,
            )
        return len(rows)

    def upsert_commit(self, commit: CommitRecord) -> None:
        """Insert or update a single commit record."""
        self.upsert_commits([commit])

    def upsert_invariants(self, invariants: Iterable[InvariantRecord]) -> int:
        """Insert or update invariant records in bulk."""
        now = _utc_now_iso()
        rows = [
            (
                inv.symbol_id or "",
                normalize_repo_path(inv.file_path),
                inv.commit_hash,
                inv.signal_type,
                float(inv.confidence),
                inv.summary,
                inv.created_at or now,
            )
            for inv in invariants
        ]
        if not rows:
            return 0
        with self.transaction():
            self._conn.executemany(
                """
                INSERT INTO invariants (
                    symbol_id,
                    file_path,
                    commit_hash,
                    signal_type,
                    confidence,
                    summary,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol_id, file_path, commit_hash, signal_type) DO UPDATE SET
                    confidence = excluded.confidence,
                    summary = excluded.summary,
                    created_at = excluded.created_at
                """,
                rows,
            )
        return len(rows)

    def delete_invariants_for_commits(self, commit_hashes: Iterable[str]) -> None:
        """Remove every invariant mined from the given commits."""
        with self.transaction():
            self._conn.executemany(
                "DELETE FROM invariants WHERE commit_hash = ?",
                [(commit_hash,) for commit_hash in commit_hashes],
            )

    def upsert_invariant(self, invariant: InvariantRecord) -> None:
        """Insert or update a single invariant record."""
        self.upsert_invariants([invariant])

    def upsert_renames(self, renames: Mapping[str, str]) -> None:
        """Remember the current path of every renamed file, by its old path."""
        with self.transaction():
            self._conn.executemany(
                "INSERT OR REPLACE INTO renames (old_path, new_path) VALUES (?, ?)",
                [
                    (normalize_repo_path(old), normalize_repo_path(new))
                    for old, new in renames.items()
                ],
            )

    def upsert_anchors(self, anchors: Iterable[AnchorRecord]) -> None:
        """Remember which symbols commits changed."""
        with self.transaction():
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO anchors (
                    commit_hash, parents, old_path, file_path, symbol_ids, is_generated
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        anchor.commit_hash,
                        anchor.parents,
                        anchor.old_path,
                        anchor.file_path,
                        json.dumps(anchor.symbol_ids),
                        int(anchor.is_generated),
                    )
                    for anchor in anchors
                ],
            )

    def get_anchors(self) -> list[AnchorRecord]:
        """Return the symbols that earlier scans found for each commit and file."""
        rows = self._conn.execute(
            "SELECT commit_hash, parents, old_path, file_path, symbol_ids, is_generated FROM anchors"
        ).fetchall()
        return [
            AnchorRecord(
                commit_hash=row["commit_hash"],
                parents=row["parents"],
                old_path=row["old_path"],
                file_path=row["file_path"],
                symbol_ids=tuple(json.loads(row["symbol_ids"])),
                is_generated=bool(row["is_generated"]),
            )
            for row in rows
        ]

    def get_current_path(self, file_path: str) -> str:
        """Return the path a renamed file has now, or the same path if it was never renamed."""
        row = self._conn.execute(
            "SELECT new_path FROM renames WHERE old_path = ?", (normalize_repo_path(file_path),)
        ).fetchone()
        return row["new_path"] if row else normalize_repo_path(file_path)

    def find_moved_file(self, file_path: str, exists: Callable[[str], bool]) -> str:
        """Return where a file is now if it's gone and was renamed, or the same path."""
        return file_path if exists(file_path) else self.get_current_path(file_path)

    def get_old_paths(self, file_path: str) -> list[str]:
        """Return the paths a file had before it was renamed."""
        rows = self._conn.execute(
            "SELECT old_path FROM renames WHERE new_path = ? ORDER BY old_path",
            (normalize_repo_path(file_path),),
        ).fetchall()
        return [row["old_path"] for row in rows]

    def get_commit(self, commit_hash: str) -> CommitRecord | None:
        """Fetch a single commit by hash."""
        row = self._conn.execute(
            """
            SELECT commit_hash, author_name, author_email, authored_at,
                   subject, body, is_merge, files_changed, scanned_at
            FROM commits
            WHERE commit_hash = ?
            """,
            (commit_hash,),
        ).fetchone()
        if row is None:
            return None
        return CommitRecord(
            commit_hash=row["commit_hash"],
            author_name=row["author_name"],
            author_email=row["author_email"],
            authored_at=row["authored_at"],
            subject=row["subject"],
            body=row["body"],
            is_merge=bool(row["is_merge"]),
            files_changed=tuple(json.loads(row["files_changed"])),
            scanned_at=row["scanned_at"],
        )

    def find_commits(self, prefix: str) -> list[CommitRecord]:
        """Return the commits whose hash starts with `prefix`, which must be hexadecimal."""
        rows = self._conn.execute(
            "SELECT commit_hash FROM commits WHERE commit_hash LIKE ? ORDER BY commit_hash",
            (f"{prefix.lower()}%",),
        ).fetchall()
        commits = [self.get_commit(row["commit_hash"]) for row in rows]
        return [commit for commit in commits if commit is not None]

    def get_last_scan(self) -> datetime | None:
        """Return when the index was last written, or None if it has no commits."""
        newest = self._conn.execute("SELECT MAX(scanned_at) FROM commits").fetchone()[0]
        return datetime.fromisoformat(newest) if newest else None

    def get_known_files(self) -> set[str]:
        """Return the current path of every file that a scanned commit changed."""
        rows = self._conn.execute("SELECT files_changed FROM commits").fetchall()
        return {path for row in rows for path in json.loads(row["files_changed"])}

    def get_invariants_for_file(
        self,
        file_path: str,
        *,
        signal_type: str | None = None,
        symbol: str | None = None,
    ) -> list[InvariantDetail]:
        """Return all invariants for a normalized file path, ordered by confidence and recency.

        `symbol` picks the ones of a symbol and of everything inside it.
        """
        normalized = normalize_repo_path(file_path)
        params: list[object] = [normalized]
        sql = """
            SELECT i.id, i.symbol_id, i.file_path, i.commit_hash,
                   i.signal_type, i.confidence, i.summary, i.created_at,
                   c.subject AS commit_subject, c.author_name, c.authored_at,
                   (
                       SELECT COUNT(*) FROM invariants AS same
                       WHERE same.commit_hash = i.commit_hash AND same.signal_type != 'hotspot'
                   ) AS commit_spread
            FROM invariants AS i
            JOIN commits AS c ON c.commit_hash = i.commit_hash
            WHERE i.file_path = ?
        """
        if signal_type is not None:
            sql += " AND i.signal_type = ?"
            params.append(signal_type)
        sql += " ORDER BY i.confidence DESC, c.authored_at DESC, i.id DESC"
        rows = self._conn.execute(sql, params).fetchall()
        details = [self._row_to_detail(row) for row in rows]
        if symbol is not None:
            details = [
                d
                for d in details
                if is_part_of(d.invariant.symbol_id, normalized, symbol)
            ]
        return details

    def get_all_invariants(self) -> list[InvariantDetail]:
        """Return every invariant in the index."""
        rows = self._conn.execute(
            """
            SELECT i.id, i.symbol_id, i.file_path, i.commit_hash,
                   i.signal_type, i.confidence, i.summary, i.created_at,
                   c.subject AS commit_subject, c.author_name, c.authored_at,
                   (
                       SELECT COUNT(*) FROM invariants AS same
                       WHERE same.commit_hash = i.commit_hash AND same.signal_type != 'hotspot'
                   ) AS commit_spread
            FROM invariants AS i
            JOIN commits AS c ON c.commit_hash = i.commit_hash
            ORDER BY i.id
            """
        ).fetchall()
        return [self._row_to_detail(row) for row in rows]

    def search_invariants(
        self,
        query: str,
        *,
        file_path: str | None = None,
        signal_type: str | None = None,
        symbol: str | None = None,
        limit: int = 50,
    ) -> list[InvariantDetail]:
        """Search invariants via the FTS5 index."""
        fts_query = _build_fts_query(query)
        if not fts_query:
            return []
        params: list[object] = [fts_query]
        sql = """
            SELECT i.id, i.symbol_id, i.file_path, i.commit_hash,
                   i.signal_type, i.confidence, i.summary, i.created_at,
                   c.subject AS commit_subject, c.author_name, c.authored_at,
                   (
                       SELECT COUNT(*) FROM invariants AS same
                       WHERE same.commit_hash = i.commit_hash AND same.signal_type != 'hotspot'
                   ) AS commit_spread
            FROM invariants_fts
            JOIN invariants AS i ON i.id = invariants_fts.rowid
            JOIN commits AS c ON c.commit_hash = i.commit_hash
            WHERE invariants_fts MATCH ?
        """
        norm_file: str | None = None
        if file_path is not None:
            norm_file = normalize_repo_path(file_path)
            sql += " AND i.file_path = ?"
            params.append(norm_file)
        if signal_type is not None:
            sql += " AND i.signal_type = ?"
            params.append(signal_type)
        sql += " ORDER BY bm25(invariants_fts), i.confidence DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        details = [self._row_to_detail(row) for row in rows]
        if symbol is not None:
            details = [
                d
                for d in details
                if symbol_matches(
                    d.invariant.symbol_id,
                    norm_file or d.invariant.file_path,
                    symbol,
                )
            ]
        return details

    def get_stats(self) -> StoreStats:
        """Compute summary statistics for the database."""
        commit_count = int(self._conn.execute("SELECT COUNT(*) FROM commits").fetchone()[0])
        invariant_count = int(
            self._conn.execute("SELECT COUNT(*) FROM invariants").fetchone()[0]
        )
        file_count = int(
            self._conn.execute("SELECT COUNT(DISTINCT file_path) FROM invariants").fetchone()[0]
        )
        signal_rows = self._conn.execute(
            """
            SELECT signal_type, COUNT(*) AS cnt
            FROM invariants
            GROUP BY signal_type
            ORDER BY cnt DESC, signal_type ASC
            """
        ).fetchall()
        signal_counts = {row["signal_type"]: int(row["cnt"]) for row in signal_rows}
        return StoreStats(
            commit_count=commit_count,
            invariant_count=invariant_count,
            file_count=file_count,
            signal_counts=signal_counts,
        )

    @staticmethod
    def _row_to_detail(row: sqlite3.Row) -> InvariantDetail:
        return InvariantDetail(
            invariant=InvariantRecord(
                id=int(row["id"]),
                symbol_id=row["symbol_id"],
                file_path=row["file_path"],
                commit_hash=row["commit_hash"],
                signal_type=row["signal_type"],
                confidence=float(row["confidence"]),
                summary=row["summary"],
                created_at=row["created_at"],
            ),
            commit_subject=row["commit_subject"],
            author_name=row["author_name"],
            authored_at=row["authored_at"],
            commit_spread=int(row["commit_spread"]),
        )
