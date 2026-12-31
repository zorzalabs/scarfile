"""Decide which scars matter most, the same way for every command and MCP tool."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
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

# Tests, docs, CI and Java build files get fixed along with the code, but breaking them doesn't break it for users.
SUPPORT_FILE_WEIGHT = 0.25

# The lowest total score for a risk level. A plain bugfix from today scores about 0.25 and a revert 0.95,
# so one fresh revert or four fresh bugfixes make a place high risk, and time brings it back down.
_RISK_THRESHOLDS: tuple[tuple[str, float], ...] = (("high", 0.9), ("medium", 0.3))

# A commit that changes more places than this says less about each of them.
FOCUSED_COMMIT_SPREAD = 5

_TEST_DIRECTORIES: frozenset[str] = frozenset(
    {"__tests__", "spec", "specs", "test", "testdata", "tests"}
)
_TEST_NAME_RE = re.compile(
    r"^(?:test_.*|conftest|.*_test|.*[.](?:test|spec))[.]\w+$", re.IGNORECASE
)

_DOCS_EXTENSIONS: frozenset[str] = frozenset({".adoc", ".md", ".mdx", ".rst"})
_CI_DIRECTORIES: frozenset[str] = frozenset({".circleci", ".github", ".gitlab"})
_CI_FILES: frozenset[str] = frozenset(
    {
        ".azure-pipelines.yml",
        ".gitlab-ci.yml",
        ".pre-commit-config.yaml",
        ".travis.yml",
        "appveyor.yml",
        "azure-pipelines.yml",
        "jenkinsfile",
        "makefile",
    }
)
# Maven and Gradle files are mostly versions and plugin settings, which change along with other fixes.
_JAVA_BUILD_FILES: frozenset[str] = frozenset(
    {
        "build.gradle",
        "build.gradle.kts",
        "pom.xml",
        "settings.gradle",
        "settings.gradle.kts",
    }
)


@dataclass(frozen=True)
class Score:
    """How much a scar matters, as factors that multiply to `total`."""

    severity: float
    confidence: float
    recency: float
    repeats: float = 1.0
    location: float = 1.0
    focus: float = 1.0

    @property
    def total(self) -> float:
        """Return the score scars are ordered by."""
        return self.weight * self.recency

    @property
    def weight(self) -> float:
        """Return the score without the scar's age."""
        return self.severity * self.confidence * self.repeats * self.location * self.focus

    @property
    def breakdown(self) -> str:
        """Show how the total comes about, without the factors that change nothing."""
        factors = {
            "severity": self.severity,
            "confidence": self.confidence,
            "age": self.recency,
            "repeats": self.repeats,
            "support file": self.location,
            "wide commit": self.focus,
        }
        parts = [f"{name} {value:.2f}" for name, value in factors.items() if value != 1.0]
        return f"{self.total:.3f} = " + " × ".join(parts or ["1.00"])


@dataclass(frozen=True)
class RankedScar:
    """A scar with the score that decides its position."""

    detail: InvariantDetail
    score: Score


@dataclass(frozen=True)
class FragileSpot:
    """A symbol or file with its scars, most important first and one per commit."""

    file_path: str
    symbol_id: str
    score: float
    scars: tuple[RankedScar, ...]

    @property
    def name(self) -> str:
        """Return the symbol ID, or the file path for a file."""
        return self.symbol_id or self.file_path

    @property
    def last_date(self) -> str:
        """Return the date of the newest scar, as YYYY-MM-DD."""
        return max(scar.detail.authored_at[:10] for scar in self.scars)

    @property
    def risk(self) -> str:
        """Return how risky it is to change this place: "high", "medium" or "low"."""
        return risk_level(self.score)

    @property
    def reason(self) -> str:
        """Say in one line what happened here, such as "2 reverts, 1 bugfix"."""
        counts = Counter(scar.detail.invariant.signal_type for scar in self.scars)
        parts = []
        for signal in sorted(counts, key=lambda name: (-_SEVERITY_WEIGHT[severity_of(name)], name)):
            plural = "" if counts[signal] == 1 else "es" if signal.endswith("fix") else "s"
            parts.append(f"{counts[signal]} {signal.replace('_', ' ')}{plural}")
        return ", ".join(parts)


def severity_of(signal_type: str) -> str:
    """Return how serious a signal is, from "low" to "critical"."""
    return SIGNAL_SEVERITY.get(signal_type, "low")


def risk_level(score: float) -> str:
    """Say how risky a place with this total score is: "high", "medium" or "low"."""
    return next((level for level, lowest in _RISK_THRESHOLDS if score >= lowest), "low")


def is_test_file(file_path: str) -> bool:
    """Return True for test code, judged by its path."""
    path = PurePosixPath(file_path)
    if any(part.lower() in _TEST_DIRECTORIES for part in path.parts[:-1]):
        return True
    return _TEST_NAME_RE.match(path.name) is not None


def is_test_symbol(symbol_id: str) -> bool:
    """Return True for Rust unit tests, which live in a `tests` module next to the code."""
    file_path, _, qualname = symbol_id.partition("::")
    if PurePosixPath(file_path).suffix.lower() != ".rs":
        return False
    parts = qualname.split(".")
    return "tests" in parts or parts[0] == "test"


def is_support_file(file_path: str) -> bool:
    """Return True for tests, docs, CI and Java build configuration, judged by the path."""
    path = PurePosixPath(file_path.lower())
    return (
        is_test_file(file_path)
        or path.suffix in _DOCS_EXTENSIONS
        or path.parts[0] in _CI_DIRECTORIES
        or path.name in _CI_FILES
        or path.name in _JAVA_BUILD_FILES
    )


def _focus(commit_spread: int) -> float:
    """Return 1.0 for a commit about a few places, and less for one that sweeps the codebase."""
    return math.sqrt(min(1.0, FOCUSED_COMMIT_SPREAD / max(1, commit_spread)))


def _parse_date(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def is_since(detail: InvariantDetail, start: datetime) -> bool:
    """Return True if a scar's commit was written at `start` or later."""
    date = _parse_date(detail.authored_at)
    return date is not None and date >= start


def scars_in_path(details: Sequence[InvariantDetail], path: str) -> list[InvariantDetail]:
    """Return the scars in a file or directory. An empty path or "." is the whole repository."""
    path = path.rstrip("/")
    if path in ("", "."):
        return list(details)
    return [
        detail
        for detail in details
        if detail.invariant.file_path == path or detail.invariant.file_path.startswith(f"{path}/")
    ]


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
        fixes = len(self._commits[_spot(detail)])
        if fixes < 2:
            return 1.0
        # A revert means an attempt went wrong, so it counts twice. Every scar of a place gets the
        # same factor, so it never changes their order among themselves.
        return 1.0 + 0.25 * math.log2(fixes + len(self._reverts[_spot(detail)]))


def _log_score(score: Score, date: datetime | None, now: datetime, half_life_days: float) -> float:
    """Return a number that orders scars like `score.total`, but the same way every day.

    It uses the date where the score uses the age. With the age, rounding could swap two equally
    important scars from one day to the next, and very old ones would all score zero.
    """
    if date is None or score.weight <= 0:
        return float("-inf")
    return round(math.log2(score.weight) + min(date, now).timestamp() / 86400 / half_life_days, 9)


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
                location=SUPPORT_FILE_WEIGHT
                if is_support_file(detail.invariant.file_path)
                or is_test_symbol(detail.invariant.symbol_id)
                else 1.0,
                focus=1.0 if detail.invariant.signal_type == "hotspot" else _focus(detail.commit_spread),
            ),
        )
        for detail in details
    ]
    return sorted(ranked, key=lambda scar: _position(scar, now, half_life_days))


def rank_spots(
    details: Sequence[InvariantDetail],
    *,
    by_file: bool = False,
    now: datetime | None = None,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
) -> list[FragileSpot]:
    """Order the places that broke from most to least fragile, by the sum of their scars.

    A place is a symbol, or a file for scars without a symbol. With `by_file`, it's always the file.
    """
    now = now or datetime.now(UTC)
    # One commit can leave several scars in a file, but it's still one fix.
    spots: dict[tuple[str, str], dict[str, RankedScar]] = defaultdict(dict)
    for scar in rank_scars(details, now=now, half_life_days=half_life_days):
        inv = scar.detail.invariant
        if inv.signal_type == "hotspot":
            continue  # It sums up commits that are counted already.
        key = (inv.file_path, "" if by_file else inv.symbol_id)
        # The sum grows with every fix, so repeats must not raise it a second time.
        single = replace(scar, score=replace(scar.score, repeats=1.0))
        spots[key].setdefault(inv.commit_hash, single)

    def position(spot: FragileSpot) -> tuple[object, ...]:
        logs = [
            _log_score(scar.score, _parse_date(scar.detail.authored_at), now, half_life_days)
            for scar in spot.scars
        ]
        highest = max(logs)
        if math.isinf(highest):
            total = highest
        else:
            total = round(highest + math.log2(sum(2.0 ** (log - highest) for log in logs)), 9)
        return -total, spot.file_path, spot.symbol_id

    return sorted(
        (
            FragileSpot(
                file_path=file_path,
                symbol_id=symbol_id,
                score=sum(scar.score.total for scar in scars.values()),
                scars=tuple(scars.values()),
            )
            for (file_path, symbol_id), scars in spots.items()
        ),
        key=position,
    )
