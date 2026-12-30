"""Tests for the git processes that answer many questions."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from git_helpers import commit_file, commit_files, init_repo

from scarfile.git_batch import GitBatch


def test_reads_files_as_they_were_in_each_commit(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    first = commit_file(repo, "app.py", "one\n", "Add app")
    second = commit_file(repo, "app.py", "two\ntwo\n", "Change app")

    with GitBatch(repo) as batch:
        assert batch.read_file(second, "app.py") == b"two\ntwo\n"
        assert batch.read_file(first, "app.py") == b"one\n"


def test_a_missing_file_does_not_disturb_the_next_answer(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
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
    repo = init_repo(tmp_path / "repo")
    commit = commit_files(repo, {"odd\nname.py": "odd\n", "app.py": "app\n"}, "Add files")

    with GitBatch(repo) as batch:
        assert batch.read_file(commit, "odd\nname.py") == b"odd\n"
        assert batch.read_file(commit, "app.py") == b"app\n"


def test_can_be_closed_without_a_question_or_twice(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    batch = GitBatch(repo)
    batch.close()
    batch.close()
