"""Collect what `scarfile explain` says about a file or symbol."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from scarfile.ranking import (
    DEFAULT_HALF_LIFE_DAYS,
    FragileSpot,
    RankedScar,
    rank_scars,
    rank_spots,
)
from scarfile.store import InvariantDetail, PinnedRule


@dataclass(frozen=True)
class Place:
    """A symbol, or the file outside of any symbol, with its scars, most important first."""

    symbol_id: str
    history: FragileSpot | None
    scars: tuple[RankedScar, ...]
    is_hotspot: bool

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


def build_report(
    target: str,
    details: Sequence[InvariantDetail],
    rules: Sequence[PinnedRule],
    *,
    shown_ids: Collection[int | None] | None = None,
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
    )
