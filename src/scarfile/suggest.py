"""Guess what someone meant when a file or symbol doesn't exist."""

from __future__ import annotations

from collections.abc import Iterable
from difflib import SequenceMatcher

MAX_SUGGESTIONS = 3
_MIN_SIMILARITY = 0.7


def close_matches(wanted: str, candidates: Iterable[str], *, separator: str) -> list[str]:
    """Return the most similar candidates, best first.

    `separator` splits a name into parts: "/" for paths, "." for symbols. The last part counts on
    its own too, so "context.go" finds "src/context.go".
    """
    wanted = wanted.lower()
    wanted_end = wanted.rsplit(separator, 1)[-1]

    def similarity(candidate: str) -> float:
        name = candidate.lower()
        end = name.rsplit(separator, 1)[-1]
        whole = SequenceMatcher(None, wanted, name).ratio()
        last = SequenceMatcher(None, wanted_end, end).ratio()
        # The whole name only breaks ties between candidates with an equally similar end.
        return max(whole, 0.95 * last + 0.05 * whole)

    scored = sorted((-similarity(candidate), candidate) for candidate in set(candidates))
    # A good match makes the weak ones noise.
    lowest = max(_MIN_SIMILARITY, -scored[0][0] - 0.15) if scored else 0.0
    return [name for score, name in scored[:MAX_SUGGESTIONS] if -score >= lowest]
