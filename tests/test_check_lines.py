"""Every warning of `scarfile check` knows which changed lines it is about."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo

from scarfile.checker import check_repository
from scarfile.store import DEFAULT_RULES_RELATIVE_PATH, RuleStore

SOURCE = """\
import os


class Box:
    def load(self):
        one = 1
        return one

    def save(self):
        two = 2
        return two
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add box")
    return path


def _lines(repo: Path, symbol: str) -> tuple[int | None, int | None]:
    RuleStore(repo / DEFAULT_RULES_RELATIVE_PATH).add_rule(
        file_path="app.py", symbol_id=symbol, rule="Keep it"
    )
    (warning,) = check_repository(repo).warnings
    return warning.line, warning.end_line


def _write(repo: Path, content: str) -> None:
    (repo / "app.py").write_text(content, encoding="utf-8")


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [("", (1, 1)), ("Box", (6, 6)), ("Box.load", (6, 6)), ("Box.save", (10, 11))],
)
def test_a_warning_points_at_its_own_lines(
    repo: Path, symbol: str, expected: tuple[int, int]
) -> None:
    changed = SOURCE.replace("import os", "import re").replace("one = 1", "one = 3")
    _write(repo, changed.replace("two = 2\n        return two", "two = 4\n        return 4"))

    assert _lines(repo, symbol) == expected


def test_a_block_over_two_functions_is_cut_at_the_function(repo: Path) -> None:
    _write(repo, "\n".join(f"{line}  # new" for line in SOURCE.split("\n")))

    assert _lines(repo, "Box.load") == (5, 7)


def test_a_deleted_file_has_no_lines(repo: Path) -> None:
    (repo / "app.py").unlink()

    assert _lines(repo, "") == (None, None)
