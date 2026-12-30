"""Scanning again after every few commits has to give the same index as one scan at the end."""

from __future__ import annotations

import random
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from git_helpers import commit_file, commit_files, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import app

runner = CliRunner()

TABLES = {
    "commits": "commit_hash, author_name, authored_at, subject, body, is_merge, files_changed",
    "invariants": "symbol_id, file_path, commit_hash, signal_type, confidence, summary, created_at",
    "renames": "old_path, new_path",
    "anchors": "commit_hash, parents, old_path, file_path, symbol_ids, is_generated",
}
SUBJECTS = ("Fix a crash", "Fix a race condition", "Fix a deadlock", "Work around a bug", "Tidy up")


def _scan(repo: Path, db_path: Path) -> dict[str, list[tuple[object, ...]]]:
    """Scan into an index, and return everything in it except the time of the scan."""
    result = runner.invoke(app, ["scan", str(repo), "--db", str(db_path)])
    assert result.exit_code == 0, result.output
    with closing(sqlite3.connect(db_path)) as connection:
        return {
            table: sorted(connection.execute(f"SELECT {columns} FROM {table}").fetchall())
            for table, columns in TABLES.items()
        }


def _source(rng: random.Random) -> str:
    functions = [f"def f{number}():\n    return {rng.randrange(100)}\n" for number in range(4)]
    return "\n\n".join(functions)


class _History:
    """Makes random changes to a repository."""

    def __init__(self, repo: Path, rng: random.Random) -> None:
        self.repo = repo
        self.rng = rng
        self.count = 0
        self.edit()

    def _files(self) -> list[str]:
        return git(self.repo, "ls-files").splitlines()

    def _subject(self) -> str:
        self.count += 1
        return f"{self.rng.choice(SUBJECTS)} ({self.count})"

    def edit(self) -> None:
        name = f"{self.rng.choice('abc')}.{self.rng.choice(['py', 'py', 'py', 'txt'])}"
        # The number makes sure that there is something to commit.
        source = f"{_source(self.rng)}\n\nLAST = {self.count}\n"
        commit_file(self.repo, name, source, self._subject())

    def rename(self) -> None:
        self.count += 1
        old = self.rng.choice(self._files())
        # Some of the new names are in a folder that is skipped, which changes the older scars too.
        folder = self.rng.choice(["src", "src", "vendor"])
        (self.repo / folder).mkdir(exist_ok=True)
        git(self.repo, "mv", old, f"{folder}/{self.count}{Path(old).suffix}")
        git(self.repo, "commit", "-m", self._subject())

    def delete(self) -> None:
        files = self._files()
        if len(files) > 1:
            git(self.repo, "rm", "-q", self.rng.choice(files))
            git(self.repo, "commit", "-m", self._subject())

    def merge(self) -> None:
        git(self.repo, "switch", "-q", "-c", "topic")
        self.edit()
        git(self.repo, "switch", "-q", "main")
        commit_file(self.repo, f"m{self.count}.py", _source(self.rng), self._subject())
        git(self.repo, "merge", "-q", "--no-ff", "-m", self._subject(), "topic")
        git(self.repo, "branch", "-q", "-D", "topic")

    def amend(self) -> None:
        git(self.repo, "commit", "--amend", "-m", self._subject())

    def step(self) -> None:
        steps: list[Callable[[], None]] = [self.edit, self.rename, self.delete, self.merge, self.amend]
        self.rng.choices(steps, weights=[6, 4, 1, 2, 1])[0]()


@pytest.mark.parametrize("seed", range(4))
def test_scanning_in_steps_gives_the_same_index(tmp_path: Path, seed: int) -> None:
    rng = random.Random(seed)
    repo = init_repo(tmp_path / "repo")
    history = _History(repo, rng)
    for part in range(4):
        for _ in range(4):
            history.step()
        in_steps = _scan(repo, tmp_path / "in-steps.db")
        assert in_steps == _scan(repo, tmp_path / f"full-{part}.db")
    assert in_steps["anchors"]


def test_a_rename_moves_the_scars_that_were_already_there(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "old.py", "def f():\n    pass\n", "Fix a crash")
    _scan(repo, tmp_path / "in-steps.db")

    git(repo, "mv", "old.py", "new.py")
    git(repo, "commit", "-m", "Rename the module")
    renamed = _scan(repo, tmp_path / "in-steps.db")
    assert renamed == _scan(repo, tmp_path / "full.db")
    assert [row[0] for row in renamed["invariants"]] == ["new.py::f"]


def test_new_ignore_patterns_apply_to_old_commits(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_files(repo, {"app.py": "def f():\n    pass\n", "old.py": "def g():\n    pass\n"}, "Fix it")
    _scan(repo, tmp_path / "in-steps.db")

    (repo / ".scarfile").mkdir(exist_ok=True)
    (repo / ".scarfile" / "ignore").write_text("old.py\n", encoding="utf-8")
    without_old = _scan(repo, tmp_path / "in-steps.db")
    assert without_old == _scan(repo, tmp_path / "full-1.db")
    assert {row[1] for row in without_old["invariants"]} == {"app.py"}

    (repo / ".scarfile" / "ignore").unlink()
    with_old = _scan(repo, tmp_path / "in-steps.db")
    assert with_old == _scan(repo, tmp_path / "full-2.db")
    assert {row[1] for row in with_old["invariants"]} == {"app.py", "old.py"}


def test_the_rest_of_a_shallow_clone_corrects_its_oldest_commit(tmp_path: Path) -> None:
    origin = init_repo(tmp_path / "origin")
    commit_file(origin, "app.py", "def f():\n    return 1\n\n\ndef g():\n    return 1\n", "Add app")
    commit_file(origin, "app.py", "def f():\n    return 2\n\n\ndef g():\n    return 1\n", "Fix f")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--depth", "1", origin.as_uri(), str(clone))
    # Without its parent, the fix seems to have written the whole file.
    shallow = _scan(clone, tmp_path / "in-steps.db")
    assert {row[0] for row in shallow["invariants"]} == {"app.py::f", "app.py::g"}

    git(clone, "fetch", "-q", "--unshallow")
    complete = _scan(clone, tmp_path / "in-steps.db")
    assert complete == _scan(clone, tmp_path / "full.db")
    assert {row[0] for row in complete["invariants"]} == {"app.py::f"}
