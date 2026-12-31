"""Word the answers of the MCP server."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Annotated, Any, Literal, TypedDict

from pydantic import Field

from scarfile.checker import CheckResult
from scarfile.explain import describe_history
from scarfile.ranking import FragileSpot
from scarfile.store import PinnedRule

# An agent reads every character, so an answer to a plain question stays below this.
MAX_ANSWER_LENGTH = 4000
MAX_ENTRIES = 10
MAX_ENTRIES_ASKED_FOR = 100
_MAX_TITLE_LENGTH = 200
_MAX_FILE_LIST_LENGTH = 800
_MAX_SYMBOLS_PER_FILE = 5

Severity = Literal["critical", "high", "medium", "low"]
Risk = Literal["high", "medium", "low"]


class Rule(TypedDict):
    """A rule a person pinned. It always applies."""

    id: str
    file_path: str
    symbol_id: Annotated[str, Field(description="Empty for the whole file")]
    signal_type: str
    severity: Severity
    confidence: float
    rule: str
    created_at: str


class Scar(TypedDict):
    """Something that broke here and was fixed or reverted."""

    file_path: str
    symbol_id: Annotated[str, Field(description="Empty for the whole file")]
    signal_type: str
    severity: Severity
    confidence: float
    summary: str
    commit_hash: Annotated[str, Field(description="See what was fixed with `git show`")]
    authored_at: str


class DiffWarning(TypedDict):
    """A pinned rule or a scar of something that was changed."""

    kind: Literal["pinned_rule", "invariant"]
    severity: Severity
    signal_type: str
    confidence: float
    file_path: str
    symbol_id: Annotated[str, Field(description="Empty for the whole file")]
    message: str
    rule_id: Annotated[str, Field(description="Empty for a scar")]
    commit_hash: Annotated[str, Field(description="Empty for a pinned rule")]
    authored_at: str


class ChangedFile(TypedDict):
    """A changed file, and the first few symbols that were changed in it."""

    file_path: str
    touched_symbols: list[str]
    touched_symbol_count: int


class FragilePlace(TypedDict):
    """A symbol or file that broke before."""

    file_path: str
    symbol_id: Annotated[str, Field(description="Empty for the whole file")]
    risk_level: Risk
    break_count: int
    reason: str
    last_date: str


class _Answer(TypedDict):
    summary: Annotated[str, Field(description="Read this first")]
    auto_hint: Annotated[
        str | None, Field(description="What is wrong with the index, and the command that helps")
    ]
    repo_root: str
    scanned: Annotated[bool, Field(description="False if there is no index of the history")]
    next_offset: Annotated[int | None, Field(description="Pass this as offset to get the next entries")]


class SymbolAnswer(_Answer):
    """What broke in a file or symbol, and the rules for it."""

    file_path: str
    symbol_name: str | None
    has_rules: bool
    risk_level: Risk | Literal["none"]
    total_count: int
    pinned_rules: list[Rule]
    invariants: list[Scar]


class DiffAnswer(_Answer):
    """What a change touches that broke before, and the rules for it."""

    has_rules: bool
    risk_level: Risk | Literal["none"]
    modified_file_count: int
    modified_files: list[ChangedFile]
    warning_count: int
    reviewed_count: Annotated[int, Field(description="Scars left out because a person reviewed them")]
    warnings: list[DiffWarning]


class SearchAnswer(_Answer):
    """The scars and rules that match a query."""

    query: str
    has_rules: bool
    total_count: int
    pinned_rules: list[Rule]
    invariants: list[Scar]


class TopAnswer(_Answer):
    """The places that broke most."""

    path: str
    total_count: int
    places: list[FragilePlace]


_NO_INDEX = "Without an index, nobody knows what broke here."


def summarize_target(
    target: str,
    history: FragileSpot | None,
    rules: Sequence[PinnedRule],
    *,
    around_count: int,
    is_scanned: bool,
) -> str:
    """Say what broke in a file or symbol, and what to keep."""
    if history is not None:
        parts = [f"{target}: {history.risk} risk. {describe_history(history)}"]
    elif is_scanned:
        parts = [f"{target}: nothing broke here in the history that was scanned."]
    else:
        parts = [f"{target}: {_NO_INDEX}"]
    if around_count:
        parts.append(f"The code around it broke {_times(around_count)}.")
    if rules:
        parts.append(f"{_count(len(rules), 'pinned rule')} to keep.")
    if history is not None:
        parts.append("Before you edit, make sure your change doesn't undo these fixes.")
    return " ".join(parts)


def summarize_check(result: CheckResult) -> str:
    """Say what a change touches, and what to keep."""
    if not result.targets:
        return "There are no changes to check."
    parts = []
    if result.spots:
        worst = result.spots[0]
        name = worst.symbol_id or worst.file_path
        parts.append(
            f"{worst.risk.capitalize()} risk: your change touches "
            f"{_count(len(result.spots), 'place')} that broke before. "
            f"The most fragile is {name}. {describe_history(worst)}"
        )
    elif result.db_exists:
        parts.append("Your change touches nothing that broke before.")
    else:
        parts.append(_NO_INDEX)
    rules = sum(warning.kind == "pinned_rule" for warning in result.warnings)
    if rules:
        parts.append(f"{_count(rules, 'pinned rule')} to keep.")
    if result.reviewed:
        parts.append(f"{_count(len(result.reviewed), 'scar')} left out, because a person reviewed it.")
    if result.spots:
        parts.append("Make sure your change doesn't undo these fixes.")
    return " ".join(parts)


def summarize_search(query: str, scar_count: int, rule_count: int, *, is_scanned: bool) -> str:
    """Say how much a search found."""
    if not query:
        return "Pass a word to search for."
    if not is_scanned:
        return f"{_NO_INDEX} {_count(rule_count, 'pinned rule')} found for '{query}'."
    if not scar_count and not rule_count:
        return f"Nothing in the history or the pinned rules matches '{query}'. Try fewer words."
    return f"{_count(scar_count, 'scar')} and {_count(rule_count, 'pinned rule')} found for '{query}'."


def summarize_top(path: str, spots: Sequence[FragileSpot], *, is_scanned: bool) -> str:
    """Say how many places broke, and which is the most fragile."""
    where = "the repository" if path in ("", ".") else path
    if not is_scanned:
        return _NO_INDEX
    if not spots:
        return f"Nothing broke in {where} in the history that was scanned."
    worst = spots[0]
    return (
        f"{_count(len(spots), 'place')} in {where} broke before. The most fragile is "
        f"{worst.symbol_id or worst.file_path}, {worst.risk} risk. {describe_history(worst)}"
    )


def fit(
    build: Callable[[int, int], dict[str, Any]], total: int, *, limit: int | None, offset: int
) -> Any:
    """Build an answer with the entries from `start` to `end`, and say how to get the next ones.

    With a `limit`, the answer has that many entries, however long they are. Without one, it has as
    many as fit, but at least one. Otherwise, the next offset would never get past a long entry.
    """
    start = min(max(0, offset), total)
    shown = min(total - start, MAX_ENTRIES if limit is None else limit)
    while True:
        end = start + shown
        answer = build(start, end)
        answer["next_offset"] = end if shown and end < total else None
        if shown < total:
            answer["summary"] += _describe_page(start, end, total)
        if limit is not None or shown <= 1 or _length(answer) <= MAX_ANSWER_LENGTH:
            return answer
        shown -= 1


def _describe_page(start: int, end: int, total: int) -> str:
    if start == end:
        return f" None of the {total} entries are shown."
    page = f" Entries {start + 1} to {end} of {total} are shown, most important first."
    return page if end == total else f"{page} For more, call this again with offset {end}."


def _length(answer: dict[str, Any]) -> int:
    # The server sends it with the same indentation.
    return len(json.dumps(answer, indent=2, ensure_ascii=False))


def shorten(title: str) -> str:
    """Cut an extremely long commit title. `git show` has the rest."""
    return title if len(title) <= _MAX_TITLE_LENGTH else title[: _MAX_TITLE_LENGTH - 1] + "…"


def list_files(result: CheckResult) -> list[ChangedFile]:
    """List the changed files, those with warnings first, as far as there is room."""
    with_warnings = {warning.file_path for warning in result.warnings}
    files: list[ChangedFile] = []
    for target in sorted(result.targets, key=lambda target: target.file_path not in with_warnings):
        files.append(
            {
                "file_path": target.file_path,
                "touched_symbols": list(target.touched_symbols[:_MAX_SYMBOLS_PER_FILE]),
                "touched_symbol_count": len(target.touched_symbols),
            }
        )
        if len(files) > 1 and _length({"files": files}) > _MAX_FILE_LIST_LENGTH:
            files.pop()
            break
    return files


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _times(number: int) -> str:
    return "once" if number == 1 else f"{number} times"
