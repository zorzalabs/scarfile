"""Collect what `scarfile explain` says about a file or symbol."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from scarfile.ranking import (
    DEFAULT_HALF_LIFE_DAYS,
    FragileSpot,
    RankedScar,
    rank_scars,
    rank_spots,
)
from scarfile.store import (
    CommitRecord,
    InvariantDetail,
    PinnedRule,
    canonicalize_symbol_id,
    is_part_of,
)
from scarfile.symbol_names import ancestor_symbol_ids

PLACES_SHOWN = 5
SCARS_SHOWN_PER_PLACE = 2
SCARS_SHOWN_FOR_ONE_PLACE = 10


@dataclass(frozen=True)
class Place:
    """A symbol, or the file outside of any symbol, with its scars, most important first."""

    symbol_id: str
    history: FragileSpot | None
    scars: tuple[RankedScar, ...]
    is_hotspot: bool
    hidden_scars: int = 0

    @property
    def name(self) -> str:
        """Return the symbol's name without its file."""
        return self.symbol_id.partition("::")[2] or "Whole file"


@dataclass(frozen=True)
class Report:
    """Everything `explain` knows about its target.

    `history` covers every scar of the target, also when `places` only has some of them.
    """

    target: str
    history: FragileSpot | None
    rules: tuple[PinnedRule, ...]
    places: tuple[Place, ...]
    hidden_places: tuple[Place, ...] = ()
    # False if there is no index, so nobody knows whether anything broke.
    is_scanned: bool = True


@dataclass(frozen=True)
class CommitReport:
    """What one commit was about, and the scars it left, most important first."""

    commit: CommitRecord
    scars: tuple[RankedScar, ...]
    hidden_scars: int = 0


def describe_history(history: FragileSpot) -> str:
    """Say how often a place broke, when last, and what it was."""
    count = len(history.scars)
    if count == 1:
        return f"Broke once, on {history.last_date}: {history.reason}."
    return f"Broke {count} times, last on {history.last_date}: {history.reason}."


def build_commit_report(
    commit: CommitRecord,
    details: Sequence[InvariantDetail],
    *,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
    now: datetime | None = None,
) -> CommitReport:
    """Collect what `explain <commit>` shows.

    `details` are all scars of the repository, because the other fixes of a place count for its score.
    """
    ranked = rank_scars(details, half_life_days=half_life_days, now=now)
    # Hotspots are about several commits, not this one.
    return CommitReport(
        commit,
        tuple(
            scar
            for scar in ranked
            if scar.detail.invariant.commit_hash == commit.commit_hash
            and scar.detail.invariant.signal_type != "hotspot"
        ),
    )


def fold_commit_report(report: CommitReport, *, limit: int | None = None) -> CommitReport:
    """Keep only the most important scars of a commit."""
    shown = limit or SCARS_SHOWN_FOR_ONE_PLACE
    hidden = max(0, len(report.scars) - shown)
    return replace(report, scars=report.scars[:shown], hidden_scars=hidden)


def build_report(
    target: str,
    details: Sequence[InvariantDetail],
    rules: Sequence[PinnedRule],
    *,
    shown_ids: Collection[int | None] | None = None,
    is_scanned: bool = True,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
    now: datetime | None = None,
) -> Report:
    """Group a target's scars by symbol, most fragile first.

    `details` are all scars of the target. `shown_ids` picks the ones to list, by default all but the
    hotspots, which only sum up the others.
    """
    now = now or datetime.now(UTC)
    history = rank_spots(details, by_file=True, half_life_days=half_life_days, now=now)
    spots = rank_spots(details, half_life_days=half_life_days, now=now)
    spot_by_symbol = {spot.symbol_id: spot for spot in spots}
    hotspots = {d.invariant.symbol_id for d in details if d.invariant.signal_type == "hotspot"}

    listed: dict[str, list[RankedScar]] = defaultdict(list)
    for scar in rank_scars(details, half_life_days=half_life_days, now=now):
        inv = scar.detail.invariant
        if inv.id in shown_ids if shown_ids is not None else inv.signal_type != "hotspot":
            listed[inv.symbol_id].append(scar)

    order = [*spot_by_symbol, *(symbol for symbol in listed if symbol not in spot_by_symbol)]
    return Report(
        target=target,
        history=history[0] if history else None,
        rules=tuple(rules),
        places=tuple(
            Place(symbol, spot_by_symbol.get(symbol), tuple(listed[symbol]), symbol in hotspots)
            for symbol in order
            if symbol in listed
        ),
        is_scanned=is_scanned,
    )


def rules_that_apply(
    rules: Sequence[PinnedRule], file_path: str, symbol: str | None
) -> list[PinnedRule]:
    """Return the rules `scarfile check` can apply to a change of this symbol, or all without one."""
    if symbol is None:
        return list(rules)
    around = ancestor_symbol_ids(canonicalize_symbol_id(file_path, symbol))
    return [
        rule
        for rule in rules
        if not rule.symbol_id
        or rule.symbol_id in around
        or is_part_of(rule.symbol_id, file_path, symbol)
    ]


def fold_report(report: Report, *, limit: int | None = None) -> Report:
    """Keep only the most important places and scars.

    `limit` is the number of places, or of scars if there is only one place.
    """
    if len(report.places) == 1:
        (place,) = report.places
        return replace(report, places=(_fold_place(place, limit or SCARS_SHOWN_FOR_ONE_PLACE),))
    shown = limit or PLACES_SHOWN
    return replace(
        report,
        places=tuple(_fold_place(place, SCARS_SHOWN_PER_PLACE) for place in report.places[:shown]),
        hidden_places=report.places[shown:],
    )


def _fold_place(place: Place, shown: int) -> Place:
    hidden = max(0, len(place.scars) - shown)
    return replace(place, scars=place.scars[:shown], hidden_scars=hidden)
