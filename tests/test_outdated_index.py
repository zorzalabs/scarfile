"""An index written by another version of scarfile."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import (
    check_diff_risk,
    check_symbol_invariants,
    search_repo_scars,
)
from scarfile.store import (
    DEFAULT_DB_RELATIVE_PATH,
    CommitRecord,
    InvariantRecord,
    ScarStore,
    is_index_outdated,
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A scanned repository whose index looks like one from 0.1, with a scar 0.2 wouldn't record."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", "x = 1\n", "feat: add app (#1)")
    commit_file(path, "app.py", "x = 2\n", "fix: wrong value of x")
    CliRunner().invoke(app, ["scan", str(path)])

    db_path = path / DEFAULT_DB_RELATIVE_PATH
    with ScarStore(db_path) as store:
        store.upsert_commit(CommitRecord("0" * 40, "A", "a@example.com", "2020-01-01", "old (#1)"))
        store.upsert_invariant(InvariantRecord("app.py", "0" * 40, "issue_ref", 0.6, "old (#1)"))
    _set_version(db_path, 0)
    return path


def _set_version(db_path: Path, version: int) -> None:
    with closing(sqlite3.connect(db_path)) as connection:
        connection.execute(f"PRAGMA user_version = {version}")


def test_a_new_index_is_up_to_date(tmp_path: Path) -> None:
    ScarStore(tmp_path / "new.db").close()

    assert not is_index_outdated(tmp_path / "new.db")


@pytest.mark.parametrize("version", [0, 999])
def test_an_index_from_another_version_is_outdated(repo: Path, version: int) -> None:
    db_path = repo / DEFAULT_DB_RELATIVE_PATH
    _set_version(db_path, version)

    # Opening the index must not make it look up to date.
    ScarStore(db_path).close()

    assert is_index_outdated(db_path)


def test_a_missing_or_broken_index_is_not_called_outdated(tmp_path: Path) -> None:
    (tmp_path / "broken.db").write_bytes(b"not a database" * 100)

    assert not is_index_outdated(tmp_path / "broken.db")
    assert not is_index_outdated(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()


def test_scan_rebuilds_an_outdated_index(repo: Path) -> None:
    runner = CliRunner()

    first = runner.invoke(app, ["scan", str(repo)])
    second = runner.invoke(app, ["scan", str(repo)])

    assert "rebuilt" in first.output
    assert "issue_ref" not in first.output
    assert "rebuilt" not in second.output
    with ScarStore(repo / DEFAULT_DB_RELATIVE_PATH) as store:
        assert store.get_stats().signal_counts == {"bugfix": 1}


def test_check_asks_for_a_new_scan(repo: Path) -> None:
    (repo / "app.py").write_text("x = 3\n", encoding="utf-8")
    command = ["check", "--strict", "--repo", str(repo)]

    before = CliRunner().invoke(app, command)
    CliRunner().invoke(app, ["scan", str(repo)])
    after = CliRunner().invoke(app, command)

    # The old scars still count, so the exit code stays the same.
    assert before.exit_code == after.exit_code == 1
    assert "scarfile scan" in before.stderr
    assert after.stderr == ""


def test_explain_asks_for_a_new_scan(repo: Path) -> None:
    command = ["explain", "app.py", "--repo", str(repo)]

    before = CliRunner().invoke(app, command)
    CliRunner().invoke(app, ["scan", str(repo)])
    after = CliRunner().invoke(app, command)

    assert before.exit_code == after.exit_code == 0
    assert "scarfile scan" in before.stderr
    assert after.stderr == ""


def test_mcp_answers_ask_for_a_new_scan(repo: Path) -> None:
    (repo / "app.py").write_text("x = 3\n", encoding="utf-8")
    diff = git(repo, "diff") + "\n"

    def hints() -> list[str | None]:
        return [
            check_symbol_invariants("app.py", repo_path=str(repo))["auto_hint"],
            check_diff_risk(diff, repo_path=str(repo))["auto_hint"],
            search_repo_scars("value", repo_path=str(repo))["auto_hint"],
        ]

    assert all(hint and "scarfile scan" in hint for hint in hints())

    CliRunner().invoke(app, ["scan", str(repo)])
    assert hints() == [None, None, None]
