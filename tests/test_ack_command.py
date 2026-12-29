"""Tests for the `scarfile ack` command."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app
from scarfile.reviews import DEFAULT_REVIEWS_RELATIVE_PATH

SOURCE = "class Box:\n    def load(self):\n        return 1\n\n    def save(self):\n        return 1\n"


def _run(repo: Path, *args: str) -> Result:
    return CliRunner().invoke(app, [*args, "--repo", str(repo)])


def _stage(repo: Path, content: str) -> None:
    (repo / "app.py").write_text(content, encoding="utf-8")
    git(repo, "add", "app.py")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A scanned repository with two scars on `Box.load`, and a staged change to it."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add box")
    commit_file(path, "app.py", SOURCE.replace("1", "2", 1), "fix: wrong number")
    commit_file(path, "app.py", SOURCE.replace("1", "3", 1), "fix: wrong number again")
    CliRunner().invoke(app, ["scan", str(path)])
    _stage(path, SOURCE.replace("1", "4", 1))
    return path


def _suggested_command(output: str) -> list[str]:
    match = re.search(r"scarfile (ack .*)", output)
    assert match, output
    return [arg if arg != "..." else "Checked with QA" for arg in shlex.split(match[1])]


def test_the_command_that_check_suggests_lets_the_change_pass(repo: Path) -> None:
    blocked = _run(repo, "check", "--staged", "--strict")
    assert blocked.exit_code == 1, blocked.output

    reviewed = _run(repo, *_suggested_command(blocked.output))
    assert reviewed.exit_code == 0, reviewed.output
    assert "fix: wrong number again" in reviewed.output
    assert "git add .scarfile/reviews.json" in reviewed.output

    passed = _run(repo, "check", "--staged", "--strict")
    assert passed.exit_code == 0, passed.output

    _stage(repo, SOURCE.replace("1", "5", 1))
    assert _run(repo, "check", "--staged", "--strict").exit_code == 1


def test_a_review_is_stored_with_its_reason(repo: Path) -> None:
    commit = git(repo, "rev-parse", "HEAD")

    result = _run(repo, "ack", commit[:8], "app.py::load", "--reason", " Keeps list[int] ")

    assert result.exit_code == 0, result.output
    assert "Keeps list[int]" in result.output
    (stored,) = json.loads((repo / DEFAULT_REVIEWS_RELATIVE_PATH).read_text(encoding="utf-8"))
    assert stored["commit_hash"] == commit
    assert stored["symbol_id"] == "app.py::Box.load"
    assert stored["reason"] == "Keeps list[int]"


def test_a_file_renamed_in_the_same_change_can_be_reviewed(repo: Path) -> None:
    git(repo, "mv", "app.py", "box.py")
    blocked = _run(repo, "check", "--staged", "--strict")
    assert "box.py::Box.load" in blocked.output

    assert _run(repo, *_suggested_command(blocked.output)).exit_code == 0
    assert _run(repo, "check", "--staged", "--strict").exit_code == 0


def test_staged_reviews_the_staged_version(repo: Path) -> None:
    (repo / "app.py").write_text(SOURCE.replace("1", "9", 1), encoding="utf-8")
    refs = [git(repo, "rev-parse", name)[:8] for name in ("HEAD", "HEAD~1")]

    _run(repo, "ack", *refs, "app.py::Box.load", "--reason", "ok")
    assert _run(repo, "check", "--staged", "--strict").exit_code == 1

    _run(repo, "ack", *refs, "app.py::Box.load", "--reason", "ok", "--staged")
    assert _run(repo, "check", "--staged", "--strict").exit_code == 0


@pytest.mark.parametrize(
    ("commit", "target", "reason", "message"),
    [
        ("HEAD", "app.py::Box.save", "ok", "It left some on app.py::Box.load."),
        ("HEAD", "app.py", "ok", "left no scar on app.py. It left some on app.py::Box.load."),
        ("HEAD", "gone.py", "ok", "Can't read gone.py"),
        ("HEAD", "app.py::Box.load", " ", "must not be empty"),
        ("HEAD~2", "app.py::Box.load", "ok", "left no scar on app.py::Box.load."),
        ("0123abcd", "app.py::Box.load", "ok", "no scanned commit called 0123abcd"),
        ("main", "app.py::Box.load", "ok", "no scanned commit called main"),
    ],
)
def test_mistakes_are_explained_and_store_nothing(
    repo: Path, commit: str, target: str, reason: str, message: str
) -> None:
    if commit.startswith("HEAD"):
        commit = git(repo, "rev-parse", commit)

    result = _run(repo, "ack", commit, target, "--reason", reason)

    assert result.exit_code == 1, result.output
    assert message in result.stderr
    assert not (repo / DEFAULT_REVIEWS_RELATIVE_PATH).exists()


def test_without_an_index_it_says_to_scan(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "empty")

    result = _run(repo, "ack", "0123abcd", "app.py", "--reason", "ok")

    assert result.exit_code == 1
    assert "scarfile scan" in result.stderr


def test_a_name_that_fits_two_symbols_is_not_guessed(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    two = SOURCE + "\n\n" + SOURCE.replace("Box", "Bag")
    commit_file(repo, "app.py", two, "feat: add boxes")
    commit = commit_file(repo, "app.py", two.replace("1", "2"), "fix: wrong numbers")
    CliRunner().invoke(app, ["scan", str(repo)])

    result = _run(repo, "ack", commit, "app.py::load", "--reason", "ok")

    assert result.exit_code == 1
    assert "app.py::Bag.load, app.py::Box.load" in result.stderr
