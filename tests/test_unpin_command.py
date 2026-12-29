"""Tests for the `scarfile unpin` command."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app
from scarfile.store import DEFAULT_RULES_RELATIVE_PATH, RuleStore


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with two pinned rules."""
    path = init_repo(tmp_path / "repo")
    store = RuleStore(path / DEFAULT_RULES_RELATIVE_PATH)
    store.add_rule(file_path="auth.py", symbol_id="verify", rule="Keep list[str]", rule_id="first")
    store.add_rule(file_path="README.md", rule="Keep steps short", rule_id="second")
    return path


def _unpin(repo: Path, rule_id: str) -> Result:
    return CliRunner().invoke(app, ["unpin", rule_id, "--repo", str(repo)])


def test_unpin_removes_one_rule_and_shows_it(repo: Path) -> None:
    result = _unpin(repo, "first")

    assert result.exit_code == 0, result.output
    assert "auth.py::verify" in result.output
    assert "Keep list[str]" in result.output
    left = RuleStore(repo / DEFAULT_RULES_RELATIVE_PATH).load()
    assert [rule.id for rule in left] == ["second"]


def test_unpin_with_an_unknown_id_changes_nothing(repo: Path) -> None:
    rules_path = repo / DEFAULT_RULES_RELATIVE_PATH
    before = rules_path.read_bytes()

    result = _unpin(repo, "missing")

    assert result.exit_code == 1
    assert "missing" in result.stderr
    assert rules_path.read_bytes() == before


def test_unpin_without_a_rules_file_does_not_create_one(tmp_path: Path) -> None:
    empty = init_repo(tmp_path / "empty")

    result = _unpin(empty, "first")

    assert result.exit_code == 1
    assert not (empty / ".scarfile").exists()
