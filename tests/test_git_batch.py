"""Tests for the git processes that answer many questions."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from git_helpers import commit_file, commit_files, git, init_repo

from scarfile.git_batch import GitBatch


def _repo(tmp_path: Path) -> Path:
    """Create a repository that stores plain "\\n", also for files written on Windows."""
    repo = init_repo(tmp_path / "repo")
    git(repo, "config", "core.autocrlf", "input")
    return repo


def test_reads_files_as_they_were_in_each_commit(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = commit_file(repo, "app.py", "one\n", "Add app")
    second = commit_file(repo, "app.py", "two\ntwo\n", "Change app")

    with GitBatch(repo) as batch:
        assert batch.read_file(second, "app.py") == b"two\ntwo\n"
        assert batch.read_file(first, "app.py") == b"one\n"


def test_a_missing_file_does_not_disturb_the_next_answer(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    commit = commit_files(repo, {"a b.py": "spaces\n", "empty.py": "", "src/x.py": "x"}, "Add files")

    with GitBatch(repo) as batch:
        assert batch.read_file(commit, "no such file.py") is None
        assert batch.read_file(commit, "a b.py") == b"spaces\n"
        assert batch.read_file("0" * 40, "a b.py") is None
        assert batch.read_file(commit, "empty.py") == b""
        assert batch.read_file(commit, "src") is None
        assert batch.read_file(commit, "src/x.py") == b"x"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no line breaks in file names")
def test_reads_a_file_with_a_line_break_in_its_name(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    commit = commit_files(repo, {"odd\nname.py": "odd\n", "app.py": "app\n"}, "Add files")

    with GitBatch(repo) as batch:
        assert batch.read_file(commit, "odd\nname.py") == b"odd\n"
        assert batch.read_file(commit, "app.py") == b"app\n"


def test_can_be_closed_without_a_question_or_twice(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    batch = GitBatch(repo)
    batch.close()
    batch.close()


def test_reads_the_diff_of_each_commit(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = commit_file(repo, "app.py", "one\n", "Add app")
    second = commit_file(repo, "app.py", "two\n", "Change app")

    with GitBatch(repo) as batch:
        diff = batch.read_diff(second, ["--unified=0"])
        assert b"-one\n+two\n" in diff
        root_diff = batch.read_diff(first, ["--unified=0"])
        assert b"+one\n" in root_diff
        assert b"two" not in root_diff
        assert batch.read_diff("0" * 40, ["--unified=0"]) == b""
        assert batch.read_diff(second, ["--unified=0"]) == diff


def test_an_empty_commit_has_an_empty_diff(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    commit_file(repo, "app.py", "one\n", "Add app")
    git(repo, "commit", "--allow-empty", "-m", "Nothing")

    with GitBatch(repo) as batch:
        assert batch.read_diff(git(repo, "rev-parse", "HEAD"), []) == b""


def test_the_diff_of_a_merge_is_what_it_brought_in(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    commit_file(repo, "app.py", "one\n", "Add app")
    git(repo, "switch", "-c", "topic")
    commit_file(repo, "topic.py", "topic\n", "Add topic")
    git(repo, "switch", "main")
    commit_file(repo, "main.py", "main\n", "Add main")
    git(repo, "merge", "--no-ff", "-m", "Merge topic", "topic")

    with GitBatch(repo) as batch:
        diff = batch.read_diff(git(repo, "rev-parse", "HEAD"), ["--unified=0"])
    assert b"topic.py" in diff
    assert b"main.py" not in diff


def test_a_diff_that_contains_the_end_marker_is_read_to_the_end(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = commit_file(repo, "app.py", "one\n", "Add app")
    commit = commit_file(repo, "app.py", f"end of {first}\nend of\n", "Change app")

    with GitBatch(repo) as batch:
        assert batch.read_diff(commit, ["--unified=0"]).endswith(b"+end of\n")


def test_goes_on_after_a_damaged_object(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    commit_file(repo, "app.py", "one\n", "Add app")
    damaged = commit_file(repo, "app.py", "two\n", "Change app")
    commit_file(repo, "app.py", "three\n", "Change app again")
    good = commit_file(repo, "app.py", "four\n", "Change app a third time")
    blob = git(repo, "rev-parse", f"{damaged}:app.py")
    path = repo / ".git" / "objects" / blob[:2] / blob[2:]
    path.chmod(0o644)
    path.write_bytes(b"not an object")

    with GitBatch(repo) as batch:
        assert batch.read_diff(damaged, ["--unified=0"]) == b""
        assert b"+four\n" in batch.read_diff(good, ["--unified=0"])
        assert batch.read_file(damaged, "app.py") is None
        assert batch.read_file(good, "app.py") == b"four\n"
