"""Tests for the `scarfile rules` command."""

from __future__ import annotations

from pathlib import Path

from git_helpers import init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.store import DEFAULT_RULES_RELATIVE_PATH, RuleStore


def test_rules_lists_whole_file_and_symbol_rules(tmp_path: Path) -> None:
    """`rules` shows ID, target, date, and text for every pinned rule."""
    repo = init_repo(tmp_path / "rules_repo")
    store = RuleStore(repo / DEFAULT_RULES_RELATIVE_PATH)
    store.add_rule(
        file_path="src/auth.py",
        symbol_id="verify",
        rule="Reject expired tokens",
        rule_id="rule-sym",
        created_at="2026-12-01T12:00:00+00:00",
    )
    store.add_rule(
        file_path="README.md",
        rule="Keep steps short",
        rule_id="rule-file",
        created_at="2026-12-02T12:00:00+00:00",
    )

    result = CliRunner().invoke(app, ["rules", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    for expected in (
        "Pinned Rules (2)",
        "rule-sym",
        "src/auth.py::verify",
        "2026-12-01",
        "Reject expired tokens",
        "rule-file",
        "README.md",
        "2026-12-02",
        "Keep steps short",
    ):
        assert expected in result.output
    assert not (repo / ".scarfile" / "scarfile.db").exists()


def test_rules_empty_repository_exits_zero(tmp_path: Path) -> None:
    """With no rules, `rules` says so and exits 0 without needing a scan."""
    repo = init_repo(tmp_path / "empty_rules_repo")

    result = CliRunner().invoke(app, ["rules", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    assert "No pinned rules found." in result.output
    assert not (repo / ".scarfile" / "scarfile.db").exists()


def test_rules_outside_git_repository_exits_one(tmp_path: Path) -> None:
    """Outside a git repository, `rules` reports an error and exits 1."""
    outside = tmp_path / "not_a_repo"
    outside.mkdir()

    result = CliRunner().invoke(app, ["rules", "--repo", str(outside)])

    assert result.exit_code == 1
    assert "Not a git repository" in result.output
    assert "Traceback" not in result.output


def test_rules_file_uses_the_same_line_endings_everywhere(tmp_path: Path) -> None:
    """The file is in git, so saving it on Windows must not change every line."""
    store = RuleStore(tmp_path / "rules.json")
    store.add_rule(file_path="README.md", rule="Keep steps short")

    content = (tmp_path / "rules.json").read_bytes()

    assert b"\r" not in content
    assert content.endswith(b"]\n")
