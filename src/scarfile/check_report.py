"""Print a check result for scripts, as JSON or as annotations on a GitHub pull request."""

from __future__ import annotations

from typing import Any

from scarfile.checker import CheckResult, CheckWarning


def check_to_dict(result: CheckResult) -> dict[str, Any]:
    """Return a check result as JSON-compatible data."""
    compared = "staged" if result.staged else "working_tree"
    return {
        "compared": "branch" if result.base is not None else compared,
        "base": result.base,
        "scanned": result.db_exists,
        "index_outdated": result.db_outdated,
        "modified_files": [
            {"file_path": target.file_path, "touched_symbols": list(target.touched_symbols)}
            for target in result.targets
        ],
        "warnings": [_warning(warning) for warning in result.warnings],
        "reviewed": [_warning(warning) for warning in result.reviewed],
        "orphaned_rules": [rule.to_dict() for rule in result.orphaned_rules],
    }


def _warning(warning: CheckWarning) -> dict[str, Any]:
    return {
        "kind": warning.kind,
        "severity": warning.severity,
        "signal_type": warning.signal_type,
        "confidence": warning.confidence,
        "file_path": warning.file_path,
        "symbol_id": warning.symbol_id or None,
        "line": warning.line,
        "end_line": warning.end_line,
        "message": warning.message,
        "commit_hash": warning.commit_hash or None,
        "rule_id": warning.rule_id or None,
        "authored_at": warning.authored_at,
    }
