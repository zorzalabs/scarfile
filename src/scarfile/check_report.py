"""Print a check result for scripts, as JSON or as annotations on a GitHub pull request."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from scarfile.checker import CheckResult, CheckWarning
from scarfile.store import DEFAULT_RULES_RELATIVE_PATH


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


def github_annotations(result: CheckResult, failing: Collection[CheckWarning] = ()) -> list[str]:
    """Return workflow commands that GitHub Actions shows on the changed lines.

    There is one per function or file, because GitHub only shows about ten of a kind for each step.
    Places with a warning in `failing` become errors.
    """
    places: dict[tuple[str, str], list[CheckWarning]] = {}
    for warning in result.warnings:
        places.setdefault((warning.file_path, warning.symbol_id), []).append(warning)

    lines = [
        _annotation(
            "error" if any(warning in failing for warning in warnings) else "warning",
            _title(symbol_id.partition("::")[2] or file_path, warnings),
            "\n".join(_describe(warning) for warning in warnings),
            file=file_path,
            line=warnings[0].line,
            endLine=warnings[0].end_line,
        )
        for (file_path, symbol_id), warnings in places.items()
    ]
    if not result.db_exists:
        lines.append(
            _annotation(
                "warning",
                "scarfile has no index",
                "Only pinned rules were checked. Run `scarfile scan` first, or add --scan-if-missing.",
            )
        )
    lines.extend(
        _annotation(
            "notice",
            "Pinned rule without a target",
            f"There is no {rule.symbol_id or rule.file_path}, so this rule never applies: {rule.rule}\n"
            f"Pin it to the new place, or run: scarfile unpin {rule.id}",
            file=DEFAULT_RULES_RELATIVE_PATH.as_posix(),
        )
        for rule in result.orphaned_rules
    )
    return lines


def _title(name: str, warnings: list[CheckWarning]) -> str:
    has_rule = any(warning.kind == "pinned_rule" for warning in warnings)
    has_scar = any(warning.kind == "invariant" for warning in warnings)
    if has_rule and has_scar:
        return f"{name} broke before and has a pinned rule"
    return f"{name} has a pinned rule" if has_rule else f"{name} broke before"


def _describe(warning: CheckWarning) -> str:
    if warning.kind == "pinned_rule":
        return f"Rule: {warning.message}"
    signal = warning.signal_type.replace("_", " ")
    return f"{warning.commit_hash[:8]} ({signal}, {warning.authored_at[:10]}): {warning.message}"


def _annotation(level: str, title: str, message: str, **where: str | int | None) -> str:
    properties = {**where, "title": title}
    joined = ",".join(
        f"{name}={_escape(str(value)).replace(':', '%3A').replace(',', '%2C')}"
        for name, value in properties.items()
        if value is not None
    )
    return f"::{level} {joined}::{_escape(message)}"


def _escape(text: str) -> str:
    """Encode what would end a workflow command, like GitHub's own toolkit does."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
