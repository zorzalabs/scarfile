"""Decide which scars matter most, the same way for every command and MCP tool."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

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


@dataclass(frozen=True)
class Score:
    """How much a scar matters, as factors that multiply to `total`."""

    severity: float
    confidence: float
    recency: float

    @property
    def total(self) -> float:
        """Return the score scars are ordered by."""
        return self.severity * self.confidence * self.recency


@dataclass(frozen=True)
class RankedScar:
    """A scar with the score that decides its position."""

    detail: InvariantDetail
    score: Score


def severity_of(signal_type: str) -> str:
    """Return how serious a signal is, from "low" to "critical"."""
    return SIGNAL_SEVERITY.get(signal_type, "low")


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


def _position(scar: RankedScar) -> tuple[object, ...]:
    """Sort key: highest score first, then newest, then anything that never changes between runs."""
    detail = scar.detail
    inv = detail.invariant
    date = _parse_date(detail.authored_at)
    return (
        -scar.score.total,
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
    """Order scars from most to least important."""
    now = now or datetime.now(UTC)
    ranked = [
        RankedScar(
            detail,
            Score(
                severity=_SEVERITY_WEIGHT[severity_of(detail.invariant.signal_type)],
                confidence=detail.invariant.confidence,
                recency=_recency(_parse_date(detail.authored_at), now, half_life_days),
            ),
        )
        for detail in details
    ]
    return sorted(ranked, key=_position)
