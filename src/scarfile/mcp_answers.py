"""Word the answers of the MCP server."""

from __future__ import annotations

from collections.abc import Sequence

from scarfile.checker import CheckResult
from scarfile.explain import describe_history
from scarfile.ranking import FragileSpot
from scarfile.store import PinnedRule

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


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _times(number: int) -> str:
    return "once" if number == 1 else f"{number} times"
