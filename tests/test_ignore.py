"""Ignore patterns for `scarfile scan`."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from git_helpers import init_repo

from scarfile.ignore import IGNORE_RELATIVE_PATH, IgnoreRules

PATHS = (
    "app.py",
    "src/app.py",
    "src/api/app.py",
    "src/api/v1/routes.py",
    "docs/index.md",
    "docs/api/index.md",
    "tests/data/a.json",
    "tests/data/b.json",
    "data/a.json",
    "a b.txt",
    "#notes.txt",
    "!keep.txt",
    "[x].txt",
    "x.txt",
    "src/żółw.py",
)


@pytest.mark.parametrize(
    "patterns",
    [
        ["app.py"],
        ["/app.py"],
        ["src/app.py"],
        ["*.py"],
        ["docs/"],
        ["app.py/"],
        ["api"],
        ["/api"],
        ["src/*"],
        ["src/*.py"],
        ["src/**"],
        ["**/app.py"],
        ["**/data/*.json"],
        ["src/**/routes.py"],
        ["src/**/app.py"],
        ["**"],
        ["*"],
        ["?.txt"],
        ["[a-c].json"],
        ["[!a].json"],
        ["[^a].json"],
        ["[]x].txt"],
        ["\\[x\\].txt"],
        ["[x"],
        ["x.txt\\"],
        ["# comment", "", "x.txt"],
        ["\\#notes.txt"],
        ["\\!keep.txt"],
        ["x.txt   "],
        ["a\\ b.txt"],
        ["a b.txt"],
        ["*.py", "!app.py"],
        ["!app.py", "*.py"],
        ["src/", "!src/app.py"],
        ["src/*", "!src/api/"],
        ["src/*", "!src/api/", "src/api/v1/"],
        ["src/ż*.py"],
        ["/"],
        ["src//app.py"],
        ["src/**.py"],
    ],
    ids=" ".join,
)
def test_patterns_match_the_same_files_as_git(tmp_path: Path, patterns: list[str]) -> None:
    repo = init_repo(tmp_path / "repo")
    pattern_file = tmp_path / "patterns"
    pattern_file.write_text("\n".join(patterns) + "\n", encoding="utf-8", newline="\n")
    checked = subprocess.run(
        ["git", "-C", str(repo), "-c", f"core.excludesFile={pattern_file.as_posix()}"]
        + ["check-ignore", "--no-index", "--stdin", "-z"],
        input="\0".join(PATHS).encode(),
        capture_output=True,
        check=False,
    )
    assert checked.returncode in (0, 1), checked.stderr
    ignored_by_git = set(checked.stdout.decode().split("\0")) - {""}

    rules = IgnoreRules(patterns)

    assert {path for path in PATHS if rules.decide(path)} == ignored_by_git


def test_decision_tells_kept_files_from_unmatched_ones() -> None:
    rules = IgnoreRules(["*.json", "!CHANGELOG.md", "!vendor/"])

    assert rules.decide("data/a.json") is True
    assert rules.decide("CHANGELOG.md") is False
    assert rules.decide("vendor/lib/a.go") is False
    assert rules.decide("src/app.py") is None


def test_rules_are_read_from_the_repository(tmp_path: Path) -> None:
    ignore_file = tmp_path / IGNORE_RELATIVE_PATH
    ignore_file.parent.mkdir()
    # Notepad on Windows writes a byte order mark and "\r\n".
    ignore_file.write_bytes("\ufeffdocs/\r\n*.json\r\n".encode())

    rules = IgnoreRules.load(tmp_path, ["!a.json"])

    assert rules.decide("docs/index.md") is True
    assert rules.decide("b.json") is True
    assert rules.decide("a.json") is False


def test_no_ignore_file_means_no_decision(tmp_path: Path) -> None:
    assert IgnoreRules.load(tmp_path).decide("app.py") is None
