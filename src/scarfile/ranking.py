"""Decide which scars matter most, the same way for every command and MCP tool."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath

from scarfile.store import InvariantDetail

# After this many days a scar counts half as much, after twice as many a quarter, and so on.
DEFAULT_HALF_LIFE_DAYS = 365.0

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

_SEVERITY_WEIGHT: dict[str, float] = {"critical": 1.0, "high": 1.0, "medium": 0.6, "low": 0.3}

# Tests get fixed along with the code they cover, but breaking one doesn't break anything for users.
TEST_FILE_WEIGHT = 0.25

_TEST_DIRECTORIES: frozenset[str] = frozenset(
    {"__tests__", "spec", "specs", "test", "testdata", "tests"}
)
_TEST_NAME_RE = re.compile(
    r"^(?:test_.*|conftest|.*_test|.*[.](?:test|spec))[.]\w+$", re.IGNORECASE
)


@dataclass(frozen=True)
class Score:
    """How much a scar matters, as factors that multiply to `total`."""

    severity: float
    confidence: float
    recency: float
    repeats: float = 1.0
    location: float = 1.0

    @property
    def total(self) -> float:
        """Return the score scars are ordered by."""
        return self.severity * self.confidence * self.recency * self.repeats * self.location


@dataclass(frozen=True)
class RankedScar:
    """A scar with the score that decides its position."""

    detail: InvariantDetail
    score: Score


def severity_of(signal_type: str) -> str:
    """Return how serious a signal is, from "low" to "critical"."""
    return SIGNAL_SEVERITY.get(signal_type, "low")


def is_test_file(file_path: str) -> bool:
    """Return True for test code, judged by its path."""
    path = PurePosixPath(file_path)
    if any(part.lower() in _TEST_DIRECTORIES for part in path.parts[:-1]):
        return True
    return _TEST_NAME_RE.match(path.name) is not None


def _parse_date(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _recency(date: datetime | None, now: datetime, half_life_days: float) -> float:
    if date is None:
        return 0.0
    # A wrong clock can date a commit in the future. That shouldn't beat a commit from today.
    age_days = max(0.0, (now - date).total_seconds() / 86400)
    return 0.5 ** (age_days / half_life_days)


def _spot(detail: InvariantDetail) -> tuple[str, str]:
    """Return the place a scar belongs to: its symbol, or the file if it has none."""
    return detail.invariant.file_path, detail.invariant.symbol_id


class _RepeatCounter:
    """Count how often each symbol was fixed, and how often a fix to it was reverted."""

    def __init__(self, details: Sequence[InvariantDetail]) -> None:
        self._commits: dict[tuple[str, str], set[str]] = defaultdict(set)
        self._reverts: dict[tuple[str, str], set[str]] = defaultdict(set)
        for detail in details:
            inv = detail.invariant
            if inv.signal_type == "hotspot":
                continue
            self._commits[_spot(detail)].add(inv.commit_hash)
            if inv.signal_type == "revert":
                self._reverts[_spot(detail)].add(inv.commit_hash)

    def factor(self, detail: InvariantDetail) -> float:
        """Return 1.0 for a place that broke once, 1.25 for twice, 1.5 for four times."""
        if detail.invariant.signal_type == "hotspot":
            return 1.0  # Its confidence already comes from the number of commits.
        own = {detail.invariant.commit_hash}
        others = len(self._commits[_spot(detail)] - own)
        # A revert means an attempt went wrong, so it counts twice.
        other_reverts = len(self._reverts[_spot(detail)] - own)
        return 1.0 + 0.25 * math.log2(1 + others + other_reverts)


def _log_score(score: Score, date: datetime | None, now: datetime, half_life_days: float) -> float:
    """Return a number that orders scars like `score.total`, but the same way every day.

    It uses the date where the score uses the age. With the age, rounding could swap two equally
    important scars from one day to the next, and very old ones would all score zero.
    """
    weight = score.severity * score.confidence * score.repeats * score.location
    if date is None or weight <= 0:
        return float("-inf")
    return round(math.log2(weight) + min(date, now).timestamp() / 86400 / half_life_days, 9)


def _position(scar: RankedScar, now: datetime, half_life_days: float) -> tuple[object, ...]:
    """Sort key: highest score first, then newest, then anything that never changes between runs."""
    inv = scar.detail.invariant
    date = _parse_date(scar.detail.authored_at)
    return (
        -_log_score(scar.score, date, now, half_life_days),
        -(date.timestamp() if date else float("-inf")),
        not inv.symbol_id,
        inv.file_path,
        inv.symbol_id,
        inv.commit_hash,
        inv.signal_type,
    )


def rank_scars(
    details: Sequence[InvariantDetail],
    *,
    now: datetime | None = None,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
) -> list[RankedScar]:
    """Order scars from most to least important.

    Pass every scar of a file and filter afterwards. Repeated fixes raise the score, so a filtered
    list could come out in another order.
    """
    now = now or datetime.now(UTC)
    repeats = _RepeatCounter(details)
    ranked = [
        RankedScar(
            detail,
            Score(
                severity=_SEVERITY_WEIGHT[severity_of(detail.invariant.signal_type)],
                confidence=detail.invariant.confidence,
                recency=_recency(_parse_date(detail.authored_at), now, half_life_days),
                repeats=repeats.factor(detail),
                location=TEST_FILE_WEIGHT if is_test_file(detail.invariant.file_path) else 1.0,
            ),
        )
        for detail in details
    ]
    return sorted(ranked, key=lambda scar: _position(scar, now, half_life_days))
