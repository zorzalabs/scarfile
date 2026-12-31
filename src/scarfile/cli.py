"""Typer + Rich command-line interface for scarfile."""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn
from rich.table import Table
from rich.text import Text
from typer.core import TyperGroup

from scarfile.ast_anchor import extract_symbols, map_diff_to_symbols
from scarfile.check_report import check_to_dict, github_annotations
from scarfile.checker import (
    CheckResult,
    CheckWarning,
    check_repository,
    read_current_source,
)
from scarfile.explain import (
    build_commit_report,
    build_report,
    fold_commit_report,
    fold_report,
    rules_that_apply,
)
from scarfile.explain_json import commit_to_dict, report_to_dict
from scarfile.explain_view import SIGNAL_STYLES, render_commit, render_report
from scarfile.git_miner import (
    Anchor,
    AnchorKey,
    GitMinerError,
    MineResult,
    count_commits_since,
    find_branch_start,
    get_staged_renames,
    is_shallow,
    list_tracked_files,
    mine_repository,
    resolve_repo_root,
)
from scarfile.ignore import IgnoreRules
from scarfile.pinned_rules import follow_renames, moved_symbol_id
from scarfile.ranking import (
    DEFAULT_HALF_LIFE_DAYS,
    FragileSpot,
    RankedScar,
    is_since,
    rank_spots,
)
from scarfile.reviews import (
    DEFAULT_REVIEWS_RELATIVE_PATH,
    Review,
    ReviewStore,
    fingerprint,
)
from scarfile.scar_diff import scar_diff
from scarfile.store import (
    DEFAULT_DB_RELATIVE_PATH,
    DEFAULT_RULES_RELATIVE_PATH,
    AnchorRecord,
    BrokenFileError,
    CommitRecord,
    InvariantDetail,
    InvariantRecord,
    PinnedRule,
    RuleStore,
    ScarStore,
    StoreStats,
    canonicalize_symbol_id,
    is_index_outdated,
    is_part_of,
    normalize_repo_path,
    symbol_matches,
)
from scarfile.suggest import close_matches


class _ScarfileGroup(TyperGroup):
    """Prints the same error in every command that reads a broken file."""

    def invoke(self, ctx: typer.Context) -> object:
        try:
            return super().invoke(ctx)
        except BrokenFileError as exc:
            _print_error(exc)
            raise typer.Exit(code=1) from exc


app = typer.Typer(
    name="scarfile",
    cls=_ScarfileGroup,
    help="Mine git history for fragile bugfixes, reverts, and workarounds.",
    no_args_is_help=True,
)


HalfLifeOption = Annotated[
    float,
    typer.Option(
        "--half-life",
        min=1,
        metavar="DAYS",
        help="After this many days, a scar counts half as much for the order. "
        "Raise it to give old scars more weight.",
    ),
]


ScoresOption = Annotated[
    bool,
    typer.Option("--scores", help="Show the scores that decide the order."),
]


class OutputFormat(StrEnum):
    """How a command prints its result."""

    TEXT = "text"
    JSON = "json"


class CheckFormat(StrEnum):
    """How `check` prints its result."""

    TEXT = "text"
    JSON = "json"
    GITHUB = "github"


class Severity(StrEnum):
    """How serious a warning is. Only pinned rules are critical."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


def _version_callback(value: bool) -> bool:
    if value:
        try:
            current_version = package_version("scarfile")
        except PackageNotFoundError:
            current_version = "unknown"
        console.print(f"scarfile {current_version}")
        raise typer.Exit()
    return value


@app.callback()
def _root(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Show the installed scarfile version and exit.",
        ),
    ] = False,
) -> None:
    """Show top-level CLI options."""

console = Console()
err_console = Console(stderr=True)

TOP_SPOTS_IN_SCAN = 5
DEFAULT_HOTSPOT_THRESHOLD = 3

EXIT_WARNINGS_FOUND = 1
EXIT_NO_INDEX = 3  # 2 is what Typer uses for wrong arguments.


def _print_error(message: object) -> None:
    # Text keeps square brackets and emoji codes as they are. A plain string would be read as markup.
    err_console.print(Text.assemble(("Error:", "bold red"), f" {message}"), soft_wrap=True)


def _print_json(data: dict[str, object]) -> None:
    # Escaped, so that no console has to know the characters.
    typer.echo(json.dumps(data, indent=2))


def _print_missing_index(db_path: Path) -> None:
    err_console.print(
        Text.assemble(
            ("Database not found:", "bold red"),
            f" {db_path}\nRun ",
            ("scarfile scan", "bold"),
            " first to index git history.",
        )
    )


def _print_outdated_index() -> None:
    err_console.print(
        Text.assemble(
            ("Outdated index:", "bold yellow"),
            " it was made by another version of scarfile. Run ",
            ("scarfile scan", "bold"),
            " to rebuild it.",
        )
    )


def _print_orphaned_rules(orphaned: Iterable[PinnedRule]) -> None:
    for rule in orphaned:
        err_console.print(
            Text.assemble(
                ("Rule without a target:", "bold yellow"),
                f" there is no {rule.symbol_id or rule.file_path}, so this rule never applies: "
                f"{rule.rule}\nPin it to the new place, or remove it with ",
                (f"scarfile unpin {rule.id}", "bold"),
                ".",
            ),
            soft_wrap=True,
        )


def _print_shallow_clone(repo_root: Path) -> None:
    """Say so if a scan can't see most of the history."""
    if not is_shallow(repo_root):
        return
    err_console.print(
        Text.assemble(
            ("Partial history:", "bold yellow"),
            " this is a shallow clone, so older scars are missing. Run `git fetch --unshallow` and "
            "scan again, or set `fetch-depth: 0` for actions/checkout.",
        )
    )


def _print_how_to_review(warnings: Iterable[CheckWarning], *, staged: bool) -> None:
    """Show the command that lets the first place with scars pass."""
    scars = [warning for warning in warnings if warning.kind == "invariant"]
    if not scars:
        return
    first = scars[0]
    refs = dict.fromkeys(
        scar.commit_hash[:8]
        for scar in scars
        if (scar.file_path, scar.symbol_id) == (first.file_path, first.symbol_id)
    )
    target = shlex.quote(first.symbol_id or first.file_path)
    command = f'scarfile ack {" ".join(refs)} {target} --reason "..."' + (" --staged" if staged else "")
    console.print(Text(f"If the change is safe, mark it as reviewed:\n  {command}"), soft_wrap=True)


def _describe_index_age(repo_root: Path, store: ScarStore, *, head: str = "HEAD") -> str | None:
    """Say which commits up to `head` the index doesn't know, or return None if it knows them all."""
    behind = count_commits_since(
        repo_root, lambda commit_hash: store.get_commit(commit_hash) is not None, head=head
    )
    if behind == 0:
        return None
    if behind is None:
        return "none of the latest commits are in it"
    return f"it's {behind} commit{'' if behind == 1 else 's'} behind"


def _print_index_age(repo_root: Path, db_path: Path, *, head: str = "HEAD") -> None:
    """Say so if the index doesn't know the newest commits."""
    with ScarStore(db_path) as store:
        missing = _describe_index_age(repo_root, store, head=head)
    if missing is None:
        return
    err_console.print(
        Text.assemble(
            ("Old index:", "bold yellow"),
            f" {missing}. Run ",
            ("scarfile scan", "bold"),
            " to update it.",
        )
    )


def _text_width() -> int | None:
    """Return the width to wrap at, or None when the output goes to a file or another program."""
    return console.width if console.is_terminal or "COLUMNS" in os.environ else None


def _facts(rows: dict[str, object]) -> Text:
    """Format labelled values for a panel, with the values aligned and printed as they are."""
    width = max(len(label) for label in rows) + 2
    lines = [
        Text.assemble(
            (f"{label}:".ljust(width), "bold"), str(value).replace("\n", "\n" + " " * width)
        )
        for label, value in rows.items()
    ]
    return Text("\n").join(lines)


def _resolve_target_file(file_arg: str, repo_root: Path | None) -> str:
    candidate = Path(file_arg)
    if repo_root is not None:
        if candidate.is_absolute():
            try:
                rel = candidate.resolve().relative_to(repo_root)
                return normalize_repo_path(rel.as_posix())
            except ValueError:
                pass
        else:
            joined = (Path.cwd() / candidate).resolve()
            try:
                rel = joined.relative_to(repo_root)
                return normalize_repo_path(rel.as_posix())
            except ValueError:
                pass
    return normalize_repo_path(file_arg)


def _fail_if_unknown(
    repo_root: Path | None, db_path: Path, file_path: str, symbol: str | None
) -> None:
    """Stop with suggestions if a target without scars doesn't exist at all."""
    if repo_root is not None and (repo_root / file_path).is_dir():
        _print_error(
            f"{file_path or '.'} is a directory. To list its most fragile places, run "
            f"scarfile top --path {file_path or '.'}"
        )
        raise typer.Exit(code=1)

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
        kind = "file or scanned commit" if _COMMIT_RE.fullmatch(file_path) else "file"
        _print_unknown(kind, file_path, close_matches(file_path, files, separator="/"))
        raise typer.Exit(code=1)
    if symbol is None:
        return

    source = read_current_source(repo_root, file_path) if repo_root is not None else None
    symbols = {info.symbol_id for info in extract_symbols(source or "", file_path)}
    symbols |= {symbol_id for symbol_id in stored_symbols if symbol_id}
    # Without any symbols, the language isn't supported, so there is no telling.
    if symbols and not any(is_part_of(known, file_path, symbol) for known in symbols):
        names = [known.partition("::")[2] for known in symbols]
        _print_unknown(f"symbol in {file_path}", symbol, close_matches(symbol, names, separator="."))
        raise typer.Exit(code=1)


def _print_unknown(kind: str, name: str, suggestions: list[str]) -> None:
    message = f"There is no {kind} called {name}."
    if suggestions:
        message += f" Did you mean {' or '.join(suggestions)}?"
    _print_error(message)


def _format_signal(signal_type: str) -> Text:
    style = SIGNAL_STYLES.get(signal_type, "white")
    return Text(signal_type, style=style)


def _resolve_diff_symbols(file_path: str, source: str, file_diff: str) -> list[str]:
    return [sym.symbol_id for sym in map_diff_to_symbols(source, file_path, file_diff)]


def _build_pinned_rules_table(title: str, pinned_rules: list[PinnedRule]) -> Table:
    table = Table(
        title=Text(title),
        show_header=True,
        header_style="bold",
        show_lines=True,
    )
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("Target", style="magenta", overflow="fold")
    table.add_column("Date", style="dim", no_wrap=True)
    table.add_column("Rule")
    for rule_item in pinned_rules:
        short_date = rule_item.created_at[:10] if rule_item.created_at else ""
        table.add_row(
            Text(rule_item.id),
            Text(rule_item.symbol_id or rule_item.file_path),
            Text(short_date),
            Text(rule_item.rule),
        )
    return table


def _build_spots_table(
    title: str, spots: list[FragileSpot], *, scores: bool = False
) -> Table:
    table = Table(title=title, show_header=True, header_style="bold", show_lines=True)
    table.add_column("Where", style="magenta", overflow="fold")
    table.add_column("What happened")
    table.add_column("Last", style="dim", no_wrap=True)
    table.add_column("Look at first")
    if scores:
        table.add_column("Score", justify="right", no_wrap=True)
    for spot in spots:
        worst = spot.scars[0].detail
        row = [
            Text(spot.name),
            Text(spot.reason),
            Text(spot.last_date),
            Text(f"{worst.invariant.commit_hash[:8]} {worst.commit_subject}"),
        ]
        if scores:
            row.append(Text(f"{spot.score:.3f}"))
        table.add_row(*row)
    return table


@dataclass(frozen=True)
class _BuiltIndex:
    """What a scan found, and what the index has now."""

    result: MineResult
    db_path: Path
    was_outdated: bool
    stats: StoreStats
    scars: list[InvariantDetail]


@contextmanager
def _scan_progress() -> Iterator[Callable[[int, int], None]]:
    """Show a progress bar on stderr while the history is read, if someone can see it there."""
    with Progress(
        TextColumn("Reading git history"),
        BarColumn(),
        MofNCompleteColumn(),
        TextColumn("commits"),
        console=err_console,
        transient=True,
        disable=not err_console.is_terminal,
    ) as progress:
        task = progress.add_task("scan", total=None)
        yield lambda done, total: progress.update(task, completed=done, total=total)


def _load_anchors(db_path: Path) -> dict[AnchorKey, Anchor]:
    """Return what earlier scans found out about each commit."""
    with ScarStore(db_path) as store:
        return {
            AnchorKey(
                record.commit_hash, tuple(record.parents.split()), record.old_path, record.file_path
            ): Anchor(record.symbol_ids, record.is_generated)
            for record in store.get_anchors()
        }


def _build_index(
    repo: Path,
    db: Path | None,
    *,
    max_commits: int | None = None,
    hotspot_threshold: int = DEFAULT_HOTSPOT_THRESHOLD,
    exclude: Iterable[str] = (),
    reset: bool = False,
) -> _BuiltIndex:
    """Mine the git history and write it to the index."""
    repo_root = resolve_repo_root(repo)
    db_path = db.expanduser().resolve() if db is not None else repo_root / DEFAULT_DB_RELATIVE_PATH
    was_outdated = is_index_outdated(db_path)
    can_reuse = db_path.is_file() and not was_outdated and not reset
    ignore = IgnoreRules.load(repo_root, exclude)
    known_anchors = _load_anchors(db_path) if can_reuse else None
    with _scan_progress() as on_progress:
        result = mine_repository(
            repo_root,
            max_commits=max_commits,
            hotspot_threshold=hotspot_threshold,
            symbol_resolver=_resolve_diff_symbols,
            ignore=ignore,
            known_anchors=known_anchors,
            on_progress=on_progress,
        )

    commit_records = [
        CommitRecord(
            commit_hash=commit.commit_hash,
            author_name=commit.author_name,
            author_email=commit.author_email,
            authored_at=commit.authored_at,
            subject=commit.subject,
            body=commit.body,
            is_merge=commit.is_merge,
            files_changed=commit.canonical_files,
        )
        for commit in result.commits
    ]
    invariant_records = [
        InvariantRecord(
            symbol_id=inv.symbol_id,
            file_path=inv.file_path,
            commit_hash=inv.commit_hash,
            signal_type=inv.signal_type,
            confidence=inv.confidence,
            summary=inv.summary,
            created_at=inv.created_at,
        )
        for inv in result.invariants
    ]

    anchor_records = [
        AnchorRecord(
            commit_hash=key.commit_hash,
            parents=" ".join(key.parents),
            old_path=key.old_path,
            file_path=key.file_path,
            symbol_ids=anchor.symbol_ids,
            is_generated=anchor.is_generated,
        )
        for key, anchor in result.anchors.items()
    ]

    with ScarStore(db_path) as store:
        with store.transaction():
            # The whole history replaces the index, or it would keep commits that a rebase dropped.
            if max_commits is None or reset or was_outdated:
                store.clear()
            store.upsert_commits(commit_records)
            # A newer version may anchor or classify the same commit differently.
            store.delete_invariants_for_commits(commit.commit_hash for commit in commit_records)
            store.upsert_invariants(invariant_records)
            store.upsert_renames(result.renames)
            store.upsert_anchors(anchor_records)
        stats = store.get_stats()
        scars = store.get_all_invariants()
    return _BuiltIndex(result, db_path, was_outdated, stats, scars)


@app.command()
def scan(
    repo: Annotated[
        Path,
        typer.Argument(help="Path to the git repository to scan."),
    ] = Path("."),
    db: Annotated[
        Path | None,
        typer.Option(
            "--db",
            "-d",
            help="SQLite database path (defaults to <repo>/.scarfile/scarfile.db).",
        ),
    ] = None,
    max_commits: Annotated[
        int | None,
        typer.Option(
            "--max-commits",
            "-n",
            min=1,
            help="Maximum number of commits to inspect.",
        ),
    ] = None,
    hotspot_threshold: Annotated[
        int,
        typer.Option(
            "--hotspot-threshold",
            min=2,
            help="Minimum fix/regression commits on a file or symbol to flag a hotspot.",
        ),
    ] = DEFAULT_HOTSPOT_THRESHOLD,
    exclude: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude",
            "-x",
            metavar="PATTERN",
            help="Skip files matching a gitignore-style pattern, on top of .scarfile/ignore. "
            "Can be repeated.",
        ),
    ] = None,
    reset: Annotated[
        bool,
        typer.Option(
            "--reset",
            help="Start from an empty index and read every commit again, not only the new ones.",
        ),
    ] = False,
    half_life: HalfLifeOption = DEFAULT_HALF_LIFE_DAYS,
) -> None:
    """Scan a git repository and persist mined commits and AST-anchored invariants to SQLite."""
    try:
        built = _build_index(
            repo,
            db,
            max_commits=max_commits,
            hotspot_threshold=hotspot_threshold,
            exclude=exclude or (),
            reset=reset,
        )
    except GitMinerError as exc:
        _print_error(exc)
        raise typer.Exit(code=1) from exc
    result, db_path, stats = built.result, built.db_path, built.stats
    _print_shallow_clone(result.repo_root)

    anchored_count = sum(1 for inv in result.invariants if inv.symbol_id)
    rows: dict[str, object] = {
        "Repository": result.repo_root,
        "Database": db_path,
        "Commits": f"{len(result.commits)} scanned ({stats.commit_count} stored)",
        "Invariants": (
            f"{len(result.invariants)} extracted ({anchored_count} AST-anchored; "
            f"{stats.invariant_count} stored across {stats.file_count} files)"
        ),
    }
    if result.skipped_commits or result.skipped_files:
        rows["Skipped"] = "\n".join(
            f"{sum(reasons.values())} {noun} "
            f"({', '.join(f'{reason}: {count}' for reason, count in reasons.items())})"
            for noun, reasons in (
                ("commits", result.skipped_commits),
                ("files", result.skipped_files),
            )
            if reasons
        )
    console.print(Panel(_facts(rows), title="scarfile scan", border_style="green"))
    if built.was_outdated:
        console.print("The index was made by another version of scarfile, so it was rebuilt.")

    if not result.commits:
        console.print("[dim]Repository has no commits yet.[/dim]")
        return

    if stats.signal_counts:
        signal_table = Table(title="Detected Signals", show_header=True, header_style="bold")
        signal_table.add_column("Signal")
        signal_table.add_column("Count", justify="right")
        for signal_type, count in stats.signal_counts.items():
            signal_table.add_row(_format_signal(signal_type), str(count))
        console.print(signal_table)

    files = rank_spots(built.scars, by_file=True, half_life_days=half_life)
    if files:
        console.print(_build_spots_table("Most Fragile Files", files[:TOP_SPOTS_IN_SCAN]))
    places = rank_spots(built.scars, half_life_days=half_life)
    symbols = [spot for spot in places if spot.symbol_id]
    if symbols:
        console.print(_build_spots_table("Most Fragile Symbols", symbols[:TOP_SPOTS_IN_SCAN]))


def _format_age(moment: datetime) -> str:
    """Return how long ago something was, in the largest unit that fits."""
    seconds = max(0, int((datetime.now(UTC) - moment).total_seconds()))
    for unit, length in (("day", 86_400), ("hour", 3_600), ("minute", 60)):
        if count := seconds // length:
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    return "just now"


@app.command()
def status(
    repo: Annotated[
        Path,
        typer.Option("--repo", "-r", help="Path to the git repository."),
    ] = Path("."),
    db: Annotated[
        Path | None,
        typer.Option(
            "--db",
            "-d",
            help="SQLite database path (defaults to <repo>/.scarfile/scarfile.db).",
        ),
    ] = None,
) -> None:
    """Show how old the index is, and how many commits it's behind."""
    try:
        repo_root = resolve_repo_root(repo)
        db_path = db.expanduser().resolve() if db is not None else repo_root / DEFAULT_DB_RELATIVE_PATH
        if not db_path.exists():
            _print_missing_index(db_path)
            raise typer.Exit(code=1)
        outdated = is_index_outdated(db_path)
        with ScarStore(db_path) as store:
            stats = store.get_stats()
            last_scan = store.get_last_scan()
            missing = _describe_index_age(repo_root, store) if stats.commit_count else "it's empty"
    except GitMinerError as exc:
        _print_error(exc)
        raise typer.Exit(code=1) from exc

    if outdated:
        missing = "another version of scarfile made it"
    facts = _facts(
        {
            "Repository": repo_root,
            "Database": db_path,
            "Last scan": _format_age(last_scan) if last_scan is not None else "never",
            "Commits": stats.commit_count,
            "Invariants": f"{stats.invariant_count} across {stats.file_count} files",
            "Index": "up to date" if missing is None else f"{missing}, so run `scarfile scan`",
        }
    )
    border = "green" if missing is None else "yellow"
    console.print(Panel(facts, title="scarfile status", border_style=border))
    _print_shallow_clone(repo_root)


_AGE_RE = re.compile(r"(\d{1,5})([dwmy])", re.IGNORECASE)
_DAYS_PER_UNIT: dict[str, int] = {"d": 1, "w": 7, "m": 30, "y": 365}


def _parse_since(value: str) -> datetime:
    """Read a date such as 2026-01-31, or an age such as 90d, 12w, 6m or 2y."""
    try:
        if match := _AGE_RE.fullmatch(value.strip()):
            days = int(match[1]) * _DAYS_PER_UNIT[match[2].lower()]
            return datetime.now(UTC) - timedelta(days=days)
        return datetime.strptime(value.strip(), "%Y-%m-%d").replace(tzinfo=UTC)
    except (ValueError, OverflowError) as exc:
        raise typer.BadParameter("use a date like 2026-01-31, or an age like 90d, 6m or 2y") from exc


@app.command()
def top(
    limit: Annotated[
        int,
        typer.Option("--limit", "-l", min=1, help="How many places to list."),
    ] = 10,
    path: Annotated[
        str | None,
        typer.Option("--path", "-p", help="Only list places in this file or directory."),
    ] = None,
    since: Annotated[
        datetime | None,
        typer.Option(
            "--since",
            parser=_parse_since,
            metavar="DATE|AGE",
            help="Only count scars since a date (2026-01-31) or an age (90d, 12w, 6m, 2y).",
        ),
    ] = None,
    repo: Annotated[
        Path,
        typer.Option("--repo", "-r", help="Path to the git repository."),
    ] = Path("."),
    db: Annotated[
        Path | None,
        typer.Option(
            "--db",
            "-d",
            help="SQLite database path (defaults to <repo>/.scarfile/scarfile.db).",
        ),
    ] = None,
    half_life: HalfLifeOption = DEFAULT_HALF_LIFE_DAYS,
    scores: ScoresOption = False,
) -> None:
    """List the functions and files that broke most, and most recently."""
    try:
        repo_root = resolve_repo_root(repo)
    except GitMinerError as exc:
        _print_error(exc)
        raise typer.Exit(code=1) from exc

    db_path = db.expanduser().resolve() if db is not None else repo_root / DEFAULT_DB_RELATIVE_PATH
    if not db_path.exists():
        _print_missing_index(db_path)
        raise typer.Exit(code=1)
    if is_index_outdated(db_path):
        _print_outdated_index()

    with ScarStore(db_path) as store:
        details = store.get_all_invariants()
    if path is not None:
        target = _resolve_target_file(path, repo_root).rstrip("/")
        if target not in ("", "."):
            details = [
                detail
                for detail in details
                if detail.invariant.file_path == target
                or detail.invariant.file_path.startswith(f"{target}/")
            ]
    if since is not None:
        details = [detail for detail in details if is_since(detail, since)]

    spots = rank_spots(details, half_life_days=half_life)
    if not spots:
        console.print("[green]No scars found.[/green]")
        return
    shown = spots[:limit]
    title = f"Most Fragile ({len(shown)} of {len(spots)})"
    console.print(_build_spots_table(title, shown, scores=scores))


@app.command()
def pin(
    target: Annotated[
        str,
        typer.Argument(help="Target to pin: `<file>` or `<file>::<symbol>`."),
    ],
    rule: Annotated[
        str,
        typer.Argument(help="Human-authored invariant rule to enforce on edits."),
    ],
    repo: Annotated[
        Path,
        typer.Option("--repo", "-r", help="Path to the git repository."),
    ] = Path("."),
) -> None:
    """Pin a human-authored invariant rule to a file or AST symbol in `.scarfile/rules.json`."""
    try:
        repo_root = resolve_repo_root(repo)
    except GitMinerError as exc:
        _print_error(exc)
        raise typer.Exit(code=1) from exc

    cleaned_rule = rule.strip()
    if not cleaned_rule:
        _print_error("Rule text must not be empty.")
        raise typer.Exit(code=1)

    if "::" in target:
        raw_file, raw_symbol = target.split("::", 1)
        file_path = _resolve_target_file(raw_file, repo_root)
        symbol_part = raw_symbol.strip()
        if not file_path or not symbol_part:
            _print_error("Invalid target. Use `<file>` or `<file>::<symbol>`.")
            raise typer.Exit(code=1)
        symbol_id = f"{file_path}::{symbol_part}"
    else:
        file_path = _resolve_target_file(target, repo_root)
        if not file_path:
            _print_error("Target file path must not be empty.")
            raise typer.Exit(code=1)
        symbol_id = ""

    rules_path = repo_root / DEFAULT_RULES_RELATIVE_PATH
    saved = RuleStore(rules_path).add_rule(
        file_path=file_path,
        symbol_id=symbol_id,
        rule=cleaned_rule,
    )

    facts = _facts(
        {
            "ID": saved.id,
            "Target": saved.symbol_id or saved.file_path,
            "Rule": saved.rule,
            "File": rules_path,
        }
    )
    console.print(Panel(facts, title="scarfile pin", border_style="cyan"))


@app.command()
def rules(
    repo: Annotated[
        Path,
        typer.Option("--repo", "-r", help="Path to the git repository."),
    ] = Path("."),
) -> None:
    """List all pinned invariant rules in `.scarfile/rules.json`."""
    try:
        repo_root = resolve_repo_root(repo)
    except GitMinerError as exc:
        _print_error(exc)
        raise typer.Exit(code=1) from exc

    rules_path = repo_root / DEFAULT_RULES_RELATIVE_PATH
    pinned_rules = RuleStore(rules_path).load()
    if not pinned_rules:
        console.print("No pinned rules found.")
        return

    console.print(
        _build_pinned_rules_table(
            f"Pinned Rules ({len(pinned_rules)})",
            pinned_rules,
        )
    )


@app.command()
def unpin(
    rule_id: Annotated[
        str,
        typer.Argument(metavar="ID", help="ID of the rule, as listed by `scarfile rules`."),
    ],
    repo: Annotated[
        Path,
        typer.Option("--repo", "-r", help="Path to the git repository."),
    ] = Path("."),
) -> None:
    """Remove a pinned rule from `.scarfile/rules.json`."""
    try:
        repo_root = resolve_repo_root(repo)
    except GitMinerError as exc:
        _print_error(exc)
        raise typer.Exit(code=1) from exc

    rules_path = repo_root / DEFAULT_RULES_RELATIVE_PATH
    store = RuleStore(rules_path)
    removed = next((item for item in store.load() if item.id == rule_id), None)
    if removed is None:
        _print_error(f"There is no pinned rule with the ID {rule_id}. `scarfile rules` lists them.")
        raise typer.Exit(code=1)
    store.remove_rule(removed.id)

    facts = _facts(
        {
            "Removed": removed.id,
            "Target": removed.symbol_id or removed.file_path,
            "Rule": removed.rule,
            "File": rules_path,
        }
    )
    console.print(Panel(facts, title="scarfile unpin", border_style="cyan"))


def _scars_to_review(
    store: ScarStore, commit_name: str, file_path: str, symbol: str | None
) -> list[InvariantDetail]:
    """Return the scars one commit left at a place, or stop and say where it did leave some."""
    commits = store.find_commits(commit_name) if _COMMIT_RE.fullmatch(commit_name) else []
    if len(commits) != 1:
        _print_error(
            f"{commit_name} fits {len(commits)} commits. Use more characters of the hash."
            if commits
            else f"There is no scanned commit called {commit_name}."
        )
        raise typer.Exit(code=1)
    scars = [
        detail
        for detail in store.get_all_invariants()
        if detail.invariant.commit_hash == commits[0].commit_hash
    ]
    in_file = [scar for scar in scars if scar.invariant.file_path == file_path]
    wanted = canonicalize_symbol_id(file_path, symbol) if symbol else ""
    exact = [scar for scar in in_file if scar.invariant.symbol_id == wanted]
    if exact:
        return exact
    similar = [
        scar for scar in in_file if symbol and symbol_matches(scar.invariant.symbol_id, file_path, symbol)
    ]
    if len({scar.invariant.symbol_id for scar in similar}) == 1:
        return similar
    places = sorted(
        {scar.invariant.symbol_id or scar.invariant.file_path for scar in similar or in_file or scars}
    )
    message = f"Commit {commit_name} left no scar on {wanted or file_path}."
    if similar:
        message = f"{symbol} fits several scars of commit {commit_name}."
    if places:
        more = f" and {len(places) - 5} more" if len(places) > 5 else ""
        message += f" It left some on {', '.join(places[:5])}{more}."
    _print_error(message)
    raise typer.Exit(code=1)


@app.command()
def ack(
    commits: Annotated[
        list[str],
        typer.Argument(metavar="COMMIT...", help="Commits to review, from the Ref column of `check`."),
    ],
    target: Annotated[
        str,
        typer.Argument(help="Where they left a scar: `<file>` or `<file>::<symbol>`."),
    ],
    reason: Annotated[
        str,
        typer.Option("--reason", "-m", help="Why the change is safe. Your team sees it in git."),
    ],
    staged: Annotated[
        bool,
        typer.Option("--staged", help="Review the staged version instead of the file on disk."),
    ] = False,
    repo: Annotated[
        Path,
        typer.Option("--repo", "-r", help="Path to the git repository."),
    ] = Path("."),
    db: Annotated[
        Path | None,
        typer.Option(
            "--db",
            "-d",
            help="SQLite database path (defaults to <repo>/.scarfile/scarfile.db).",
        ),
    ] = None,
) -> None:
    """Mark scars as reviewed, so `check` lets the change pass until the code changes again."""
    try:
        repo_root = resolve_repo_root(repo)
        renamed = get_staged_renames(repo_root)
    except GitMinerError as exc:
        _print_error(exc)
        raise typer.Exit(code=1) from exc

    cleaned_reason = reason.strip()
    if not cleaned_reason:
        _print_error("The reason must not be empty.")
        raise typer.Exit(code=1)
    db_path = db.expanduser().resolve() if db is not None else repo_root / DEFAULT_DB_RELATIVE_PATH
    if not db_path.exists():
        _print_missing_index(db_path)
        raise typer.Exit(code=1)

    raw_file, _, symbol = target.partition("::")
    file_path = _resolve_target_file(raw_file, repo_root)
    source = read_current_source(repo_root, file_path, staged=staged)
    if source is None:
        _print_error(f"Can't read {file_path}, so there is no code to review.")
        raise typer.Exit(code=1)

    # The index doesn't know about a rename that isn't committed yet.
    indexed_path = renamed.get(file_path, file_path)
    with ScarStore(db_path) as store:
        scars = [
            scar
            for name in dict.fromkeys(commits)
            for scar in _scars_to_review(store, name, indexed_path, symbol.strip() or None)
        ]
    reviews = [
        Review(
            commit_hash=scar.invariant.commit_hash,
            file_path=file_path,
            symbol_id=symbol_id,
            fingerprint=fingerprint(source, file_path, symbol_id),
            reason=cleaned_reason,
            created_at=datetime.now(UTC).isoformat(),
        )
        for scar in scars
        for symbol_id in [moved_symbol_id(scar.invariant.symbol_id, file_path)]
    ]
    reviews_path = repo_root / DEFAULT_REVIEWS_RELATIVE_PATH
    ReviewStore(reviews_path).add(reviews)

    subjects = {scar.invariant.commit_hash: scar.commit_subject for scar in scars}
    facts = _facts(
        {
            "Reviewed": "\n".join(f"{name[:8]} {subject}" for name, subject in subjects.items()),
            "Target": reviews[0].symbol_id or file_path,
            "Reason": cleaned_reason,
            "File": reviews_path,
        }
    )
    console.print(Panel(facts, title="scarfile ack", border_style="cyan"))
    console.print(
        "This counts until the code changes again. Commit it together with your change: "
        f"git add {DEFAULT_REVIEWS_RELATIVE_PATH.as_posix()}",
        soft_wrap=True,
    )


def _scan_if_missing(repo: Path, db: Path | None) -> None:
    """Build the index if there is none, or if it's from before the first commit."""
    db_path = (
        db.expanduser().resolve()
        if db is not None
        else resolve_repo_root(repo) / DEFAULT_DB_RELATIVE_PATH
    )
    if db_path.exists():
        with ScarStore(db_path) as store:
            if store.get_stats().commit_count:
                return
    err_console.print("There is no index yet, so the git history is scanned once. This can take a while.")
    built = _build_index(repo, db)
    err_console.print(
        f"Found {built.stats.invariant_count} scars in {built.stats.commit_count} commits."
    )
    _print_shallow_clone(built.result.repo_root)


def _print_check_notes(result: CheckResult) -> None:
    """Say what keeps the check from being complete."""
    if not result.db_exists:
        err_console.print(
            Text.assemble(
                ("No index found:", "bold yellow"),
                f" {result.db_path}\n",
                "Only pinned rules were checked. Run ",
                ("scarfile scan", "bold"),
                " to check against git history too, or add ",
                ("--scan-if-missing", "bold"),
                ".",
            )
        )

    if result.db_outdated:
        _print_outdated_index()
    elif result.db_exists:
        # The commits of the branch itself needn't be in the index: `check` leaves out their scars.
        head = find_branch_start(result.repo_root, result.base) if result.base else "HEAD"
        _print_index_age(result.repo_root, result.db_path, head=head)
    _print_orphaned_rules(result.orphaned_rules)


def _print_check(result: CheckResult, *, strict: bool, min_severity: Severity) -> None:
    """Print the warnings as a table."""
    blocking = result.blocking(min_severity)
    if result.reviewed:
        console.print(f"[dim]{len(result.reviewed)} reviewed scar(s) not shown.[/dim]")

    scope_label = "staged diff" if result.staged else "working-tree diff"
    if result.base is not None:
        scope_label = f"branch diff against {result.base}"
    if not result.targets:
        console.print(Text(f"No modified files in {scope_label}.", style="green"))
        return

    if not result.has_warnings:
        outcome = (
            "[green]No scar warnings found[/green]"
            if result.db_exists
            else "No pinned rules matched"
        )
        console.print(f"{outcome} across {len(result.targets)} modified file(s).")
        return

    pinned_count = sum(1 for w in result.warnings if w.kind == "pinned_rule")
    inv_count = len(result.warnings) - pinned_count

    facts = _facts(
        {
            "Repository": result.repo_root,
            "Scope": f"{scope_label} ({len(result.targets)} modified file(s))",
            "Warnings": (
                f"{len(result.warnings)} total "
                f"({pinned_count} pinned rule(s), {inv_count} mined invariant(s))"
            ),
        }
    )
    console.print(
        Panel(
            facts,
            title="scarfile check",
            border_style="red" if strict and blocking else "yellow",
        )
    )

    table = Table(
        title="Matched Scars & Pinned Rules",
        show_header=True,
        header_style="bold",
        show_lines=True,
    )
    table.add_column("Source", no_wrap=True)
    table.add_column("Conf.", justify="right", no_wrap=True)
    table.add_column("Target", style="magenta", overflow="fold")
    table.add_column("Ref", style="dim", no_wrap=True)
    table.add_column("Warning")

    for warning in result.warnings:
        target_label = warning.symbol_id or warning.file_path
        ref = warning.rule_id if warning.kind == "pinned_rule" else warning.commit_hash[:8]
        table.add_row(
            _format_signal(warning.signal_type),
            f"{warning.confidence:.0%}",
            Text(target_label),
            Text(ref or "-"),
            Text(warning.message),
        )

    console.print(table)

    if strict and not blocking:
        console.print(f"None of them is {min_severity} or higher, so the check passes.")
        return
    _print_how_to_review(blocking if strict else result.warnings, staged=result.staged)


@app.command(
    epilog="Exit codes with --strict: 0 if nothing blocks, 1 if a scar or pinned rule does or the "
    "check can't run, 2 for wrong arguments, 3 if there is no index. Without --strict, warnings and "
    "a missing index exit with 0."
)
def check(
    staged: Annotated[
        bool,
        typer.Option(
            "--staged",
            help="Check staged changes (`git diff --cached`) instead of unstaged changes.",
        ),
    ] = False,
    base: Annotated[
        str | None,
        typer.Option(
            "--base",
            "-b",
            metavar="BRANCH",
            help="Check the commits of this branch since it left BRANCH, e.g. `origin/main`.",
        ),
    ] = None,
    repo: Annotated[
        Path,
        typer.Option("--repo", "-r", help="Path to the git repository."),
    ] = Path("."),
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            help="Exit with 1 when warnings are found, or with 3 when there is no index.",
        ),
    ] = False,
    scan_if_missing: Annotated[
        bool,
        typer.Option(
            "--scan-if-missing",
            help="Scan the git history first if there is no index yet, instead of failing.",
        ),
    ] = False,
    min_severity: Annotated[
        Severity,
        typer.Option(
            "--min-severity",
            help="With --strict, only fail for warnings that are at least this serious. "
            "All of them are still shown. Pinned rules are critical.",
        ),
    ] = Severity.LOW,
    db: Annotated[
        Path | None,
        typer.Option(
            "--db",
            "-d",
            help="SQLite database path (defaults to <repo>/.scarfile/scarfile.db).",
        ),
    ] = None,
    output_format: Annotated[
        CheckFormat,
        typer.Option(
            "--format",
            "-f",
            help="Print text for people, JSON for scripts, or annotations for GitHub Actions.",
        ),
    ] = CheckFormat.TEXT,
    half_life: HalfLifeOption = DEFAULT_HALF_LIFE_DAYS,
) -> None:
    """Check current git diff against mined invariants and pinned rules."""
    if staged and base is not None:
        raise typer.BadParameter("--staged and --base can't be used together.")
    try:
        if scan_if_missing:
            _scan_if_missing(repo, db)
        result = check_repository(
            repo, staged=staged, base=base, db_path=db, half_life_days=half_life
        )
    except GitMinerError as exc:
        _print_error(exc)
        raise typer.Exit(code=1) from exc

    _print_check_notes(result)
    if output_format is CheckFormat.JSON:
        _print_json(check_to_dict(result))
    elif output_format is CheckFormat.GITHUB:
        for line in github_annotations(result, result.blocking(min_severity) if strict else ()):
            typer.echo(line)
        typer.echo(
            f"scarfile: {len(result.warnings)} warning(s), {len(result.reviewed)} reviewed, "
            f"in {len(result.targets)} modified file(s)."
        )
    else:
        _print_check(result, strict=strict, min_severity=min_severity)

    if strict and result.blocking(min_severity):
        raise typer.Exit(code=EXIT_WARNINGS_FOUND)
    if strict and not result.db_exists:
        raise typer.Exit(code=EXIT_NO_INDEX)


_COMMIT_RE = re.compile(r"[0-9a-f]{7,40}", re.IGNORECASE)


def _find_commit(name: str, repo_root: Path | None, db_path: Path) -> CommitRecord | None:
    """Return the indexed commit called `name`, or None if it's the name of something else."""
    if not _COMMIT_RE.fullmatch(name) or not db_path.exists():
        return None
    if repo_root is not None and Path(name).exists():
        return None
    with ScarStore(db_path) as store:
        commits = store.find_commits(name)
    if len(commits) > 1:
        _print_error(f"{name} fits {len(commits)} commits. Use more characters of the hash.")
        raise typer.Exit(code=1)
    return commits[0] if commits else None


def _print_explanation(answer: Text | dict[str, object]) -> None:
    if isinstance(answer, Text):
        console.print(answer, soft_wrap=True)
    else:
        _print_json(answer)


def _load_diffs(
    repo_root: Path | None, db_path: Path, scars: Iterable[RankedScar]
) -> dict[tuple[str, str, str], list[str]]:
    """Read what each scar's commit changed at its place."""
    if repo_root is None:
        _print_error("--diff needs the git repository. Pass it with --repo.")
        raise typer.Exit(code=1)
    diffs = {}
    with ScarStore(db_path) as store:
        for scar in scars:
            inv = scar.detail.invariant
            diffs[inv.commit_hash, inv.file_path, inv.symbol_id] = scar_diff(
                repo_root,
                inv.commit_hash,
                inv.symbol_id,
                inv.file_path,
                store.get_old_paths(inv.file_path),
            )
    return diffs


@app.command()
def explain(
    file: Annotated[
        str,
        typer.Argument(help="File, `<file>::<symbol>`, or the hash of a commit to explain."),
    ],
    symbol: Annotated[
        str | None,
        typer.Argument(help="Optional symbol name, qualname, or symbol_id to filter by."),
    ] = None,
    repo: Annotated[
        Path,
        typer.Option("--repo", "-r", help="Path to the git repository."),
    ] = Path("."),
    db: Annotated[
        Path | None,
        typer.Option(
            "--db",
            "-d",
            help="SQLite database path (defaults to <repo>/.scarfile/scarfile.db).",
        ),
    ] = None,
    signal: Annotated[
        str | None,
        typer.Option("--signal", "-s", help="Filter invariants by signal type."),
    ] = None,
    query: Annotated[
        str | None,
        typer.Option("--query", "-q", help="Filter invariants with an FTS5 search query."),
    ] = None,
    show_all: Annotated[
        bool,
        typer.Option("--all", "-a", help="Show every place and every scar."),
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option(
            "--limit",
            "-l",
            min=1,
            help="How many places to show, or how many scars if you explain a single symbol.",
        ),
    ] = None,
    diff: Annotated[
        bool,
        typer.Option("--diff", help="Show what each commit changed in the symbol or file."),
    ] = False,
    output_format: Annotated[
        OutputFormat,
        typer.Option(
            "--format",
            "-f",
            help="Print text for people, or JSON for scripts. JSON has everything unless you set --limit.",
        ),
    ] = OutputFormat.TEXT,
    half_life: HalfLifeOption = DEFAULT_HALF_LIFE_DAYS,
    scores: ScoresOption = False,
) -> None:
    """Show what broke in a file or symbol and which rules apply, or what one commit fixed."""
    repo_root: Path | None = None
    try:
        repo_root = resolve_repo_root(repo)
    except GitMinerError as exc:
        if db is None:
            _print_error(exc)
            raise typer.Exit(code=1) from exc

    if db is not None:
        db_path = db.expanduser().resolve()
    else:
        assert repo_root is not None
        db_path = repo_root / DEFAULT_DB_RELATIVE_PATH

    rules_path = repo_root / DEFAULT_RULES_RELATIVE_PATH if repo_root is not None else None
    has_rules_file = rules_path is not None and rules_path.exists()

    if not db_path.exists() and not has_rules_file:
        _print_missing_index(db_path)
        raise typer.Exit(code=1)

    if not db_path.exists():
        err_console.print(
            Text.assemble(
                ("No index found:", "bold yellow"),
                f" {db_path}\nOnly pinned rules are shown. Run ",
                ("scarfile scan", "bold"),
                " to see what broke here too.",
            )
        )
    elif is_index_outdated(db_path):
        _print_outdated_index()
    elif repo_root is not None:
        _print_index_age(repo_root, db_path)

    as_json = output_format is OutputFormat.JSON
    fold = not show_all and (not as_json or limit is not None)

    commit = _find_commit(file, repo_root, db_path)
    if commit is not None:
        with ScarStore(db_path) as store:
            commit_report = build_commit_report(
                commit, store.get_all_invariants(), half_life_days=half_life
            )
        if fold:
            commit_report = fold_commit_report(commit_report, limit=limit)
        diffs = _load_diffs(repo_root, db_path, commit_report.scars) if diff else None
        _print_explanation(
            commit_to_dict(commit_report, diffs)
            if as_json
            else render_commit(commit_report, width=_text_width(), scores=scores, diffs=diffs)
        )
        return

    raw_file = file
    symbol_filter = symbol
    if "::" in file and symbol_filter is None:
        raw_file, symbol_filter = file.split("::", 1)
    elif symbol is not None and "::" in symbol:
        symbol_filter = symbol.split("::", 1)[1]

    target_file = _resolve_target_file(raw_file, repo_root)
    display_target = f"{target_file}::{symbol_filter}" if symbol_filter else target_file

    all_rules = RuleStore(rules_path).load() if rules_path is not None and has_rules_file else []
    details: list[InvariantDetail] = []
    shown_ids: set[int | None] | None = None
    if db_path.exists():
        with ScarStore(db_path) as store:
            if repo_root is not None:
                root = repo_root
                all_rules = follow_renames(
                    all_rules,
                    lambda path: store.find_moved_file(path, lambda name: (root / name).exists()),
                )
            current_file = store.get_current_path(target_file)
            if current_file != target_file and not store.get_invariants_for_file(target_file):
                err_console.print(Text(f"{target_file} is now {current_file}."))
                target_file = current_file
                display_target = f"{target_file}::{symbol_filter}" if symbol_filter else target_file
            details = store.get_invariants_for_file(target_file, symbol=symbol_filter)
            if signal or query:
                shown_ids = {
                    detail.invariant.id
                    for detail in details
                    if signal is None or detail.invariant.signal_type == signal
                }
            if query:
                found = store.search_invariants(query, file_path=target_file, limit=-1)
                shown_ids &= {detail.invariant.id for detail in found}

    pinned_rules = []
    if signal is None or signal == "pinned":
        file_rules = [rule for rule in all_rules if rule.file_path == target_file]
        pinned_rules = rules_that_apply(file_rules, target_file, symbol_filter)
        if query:
            q_lower = query.lower()
            pinned_rules = [
                r
                for r in pinned_rules
                if q_lower in r.rule.lower()
                or q_lower in r.symbol_id.lower()
                or q_lower in r.file_path.lower()
            ]

    names_target = [
        rule
        for rule in pinned_rules
        if symbol_filter is None or is_part_of(rule.symbol_id, target_file, symbol_filter)
    ]
    if not details and not names_target:
        _fail_if_unknown(repo_root, db_path, target_file, symbol_filter)

    report = build_report(
        display_target,
        details,
        pinned_rules,
        shown_ids=shown_ids,
        is_scanned=db_path.exists(),
        half_life_days=half_life,
    )
    if fold:
        report = fold_report(report, limit=limit)
    if not report.places and not report.rules and not as_json:
        found_none = (
            ("No matching scars for", "")
            if details and shown_ids is not None
            else ("No scars recorded for", "green")
        )
        console.print(Text.assemble(found_none, " ", (display_target, "bold"), "."))
        return
    shown_scars = [scar for place in report.places for scar in place.scars]
    diffs = _load_diffs(repo_root, db_path, shown_scars) if diff and shown_scars else None
    _print_explanation(
        report_to_dict(report, diffs)
        if as_json
        else render_report(report, width=_text_width(), scores=scores, diffs=diffs)
    )


@app.command()
def mcp() -> None:
    """Start the read-only stdio MCP server for coding agents."""
    from scarfile.mcp_server import run_stdio_server

    run_stdio_server()


def main() -> None:
    """Entry point for the `scarfile` console script."""
    for stream in (sys.stdout, sys.stderr):
        # Print "?" for characters the console can't show, instead of crashing.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    app()


if __name__ == "__main__":
    main()
