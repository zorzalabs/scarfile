"""Helpers for building scars without a repository."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from scarfile.store import InvariantDetail, InvariantRecord

NOW = datetime(2026, 12, 26, tzinfo=UTC)


def scar(
    name: str,
    *,
    signal: str = "bugfix",
    days_old: float = 0,
    confidence: float = 0.8,
    file_path: str = "app.py",
    symbol: str = "",
    date: str | None = None,
    spread: int = 1,
    subject: str | None = None,
) -> InvariantDetail:
    """Build a scar whose commit hash is `name`."""
    if date is None:
        date = (NOW - timedelta(days=days_old)).isoformat()
    return InvariantDetail(
        invariant=InvariantRecord(
            file_path=file_path,
            commit_hash=name,
            signal_type=signal,
            confidence=confidence,
            summary=subject or name,
            symbol_id=f"{file_path}::{symbol}" if symbol else "",
            created_at=date,
        ),
        commit_subject=subject or name,
        author_name="Test Author",
        authored_at=date,
        commit_spread=spread,
    )
