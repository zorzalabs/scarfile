"""Tests for what is left in the index when a scan doesn't finish."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.store import CommitRecord, ScarStore

runner = CliRunner()


def _subjects(db_path: Path) -> set[str]:
    with ScarStore(db_path) as store:
        return {detail.commit_subject for detail in store.get_all_invariants()}


@pytest.mark.parametrize("options", [[], ["--reset"]])
def test_an_interrupted_scan_leaves_the_old_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, options: list[str]
) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", "one\n", "Fix the first crash")
    db_path = repo / ".scarfile" / "scarfile.db"
    assert runner.invoke(app, ["scan", str(repo)]).exit_code == 0
    commit_file(repo, "app.py", "two\n", "Fix the second crash")

    def interrupt(*args: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(ScarStore, "upsert_renames", interrupt)
        assert runner.invoke(app, ["scan", str(repo), *options]).exit_code != 0
    assert _subjects(db_path) == {"Fix the first crash"}

    assert runner.invoke(app, ["scan", str(repo), *options]).exit_code == 0
    assert _subjects(db_path) == {"Fix the first crash", "Fix the second crash"}


def test_a_transaction_inside_another_one_does_not_save_early(tmp_path: Path) -> None:
    commit = CommitRecord("a" * 40, "Ada", "ada@example.com", "2026-01-01T00:00:00+00:00", "Fix it")
    with ScarStore(tmp_path / "scarfile.db") as store:
        with pytest.raises(RuntimeError), store.transaction():
            with store.transaction():
                store.upsert_commit(commit)
            raise RuntimeError
        assert store.get_stats().commit_count == 0

        store.upsert_commit(commit)
        assert store.get_stats().commit_count == 1
