"""Decide which scars matter most, the same way for every command and MCP tool."""

from __future__ import annotations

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


def severity_of(signal_type: str) -> str:
    """Return how serious a signal is, from "low" to "critical"."""
    return SIGNAL_SEVERITY.get(signal_type, "low")
