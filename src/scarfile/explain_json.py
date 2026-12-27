"""Turn an explain report into plain data for scripts."""

from __future__ import annotations

from typing import Any

from scarfile.explain import CommitReport, Place, Report
from scarfile.explain_view import Diffs
from scarfile.ranking import RankedScar, severity_of


def report_to_dict(report: Report, diffs: Diffs | None = None) -> dict[str, Any]:
    """Return a report as JSON-compatible data."""
    file_path, _, symbol = report.target.partition("::")
    history = report.history
    return {
        "file_path": file_path,
        "symbol": symbol or None,
        "scanned": report.is_scanned,
        "risk": history.risk if history else None,
        "break_count": len(history.scars) if history else 0,
        "last_date": history.last_date if history else None,
        "pinned_rules": [rule.to_dict() for rule in report.rules],
        "places": [_place(place, diffs) for place in report.places],
        "hidden_places": len(report.hidden_places),
    }


def commit_to_dict(report: CommitReport, diffs: Diffs | None = None) -> dict[str, Any]:
    """Return a commit report as JSON-compatible data."""
    commit = report.commit
    return {
        "commit_hash": commit.commit_hash,
        "subject": commit.subject,
        "body": commit.body,
        "author_name": commit.author_name,
        "authored_at": commit.authored_at,
        "scars": [
            {
                "file_path": scar.detail.invariant.file_path,
                "symbol_id": scar.detail.invariant.symbol_id or None,
                **_scar(scar, diffs),
            }
            for scar in report.scars
        ],
        "hidden_scars": report.hidden_scars,
    }


def _place(place: Place, diffs: Diffs | None) -> dict[str, Any]:
    return {
        "symbol_id": place.symbol_id or None,
        "risk": place.history.risk if place.history else None,
        "is_hotspot": place.is_hotspot,
        "scars": [
            {
                "commit_hash": scar.detail.invariant.commit_hash,
                "subject": scar.detail.commit_subject,
                "author_name": scar.detail.author_name,
                "authored_at": scar.detail.authored_at,
                **_scar(scar, diffs),
            }
            for scar in place.scars
        ],
        "hidden_scars": place.hidden_scars,
    }


def _scar(scar: RankedScar, diffs: Diffs | None) -> dict[str, Any]:
    inv = scar.detail.invariant
    data: dict[str, Any] = {
        "signal_type": inv.signal_type,
        "severity": severity_of(inv.signal_type),
        "confidence": inv.confidence,
        "score": round(scar.score.total, 4),
    }
    if diffs is not None:
        data["diff"] = "\n".join(diffs[inv.commit_hash, inv.file_path, inv.symbol_id])
    return data
