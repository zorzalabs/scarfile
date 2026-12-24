"""Diffs are read correctly whatever the file names, line breaks and git settings."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from git_helpers import git, init_repo
from typer.testing import CliRunner

from scarfile.ast_anchor import parse_multi_file_diff
from scarfile.checker import check_repository
from scarfile.cli import app
from scarfile.mcp_server import check_diff_risk
from scarfile.store import DEFAULT_DB_RELATIVE_PATH, ScarStore

SOURCE = "def first():\n    return 1\n\n\ndef second():\n    return 2\n"
FIXED = SOURCE.replace("2", "3")
EDITED = FIXED.replace("1", "4")


def _write(repo: Path, name: str, content: str) -> None:
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content.encode("utf-8"))


def _commit(repo: Path, name: str, content: str, message: str) -> None:
    _write(repo, name, content)
    git(repo, "add", "--", name)
    git(repo, "commit", "-m", message)


def _scanned_symbols(repo: Path, name: str) -> list[str]:
    result = CliRunner().invoke(app, ["scan", str(repo)])
    assert result.exit_code == 0, result.output
    with ScarStore(repo / DEFAULT_DB_RELATIVE_PATH) as store:
        return [s.invariant.symbol_id for s in store.get_invariants_for_file(name)]


def _checked_symbols(repo: Path) -> dict[str, tuple[str, ...]]:
    return {t.file_path: t.touched_symbols for t in check_repository(repo).targets}


NAMES = [
    "my file.py",
    "src/café.py",
    "src/日本語.py",
    "a b/c b/d.py",
    pytest.param(
        'say "hi".py', marks=pytest.mark.skipif(os.name == "nt", reason="not allowed on Windows")
    ),
    pytest.param(
        "tab\there.py", marks=pytest.mark.skipif(os.name == "nt", reason="not allowed on Windows")
    ),
]


@pytest.mark.parametrize("name", NAMES)
def test_unusual_file_names_are_anchored(tmp_path: Path, name: str) -> None:
    repo = init_repo(tmp_path / "repo")
    _commit(repo, name, SOURCE, "feat: add file")
    _commit(repo, name, FIXED, "fix: wrong number")

    assert _scanned_symbols(repo, name) == [f"{name}::second"]

    _write(repo, name, EDITED)
    assert _checked_symbols(repo) == {name: (f"{name}::first",)}


@pytest.mark.parametrize("name", NAMES)
def test_mcp_reads_diffs_with_unusual_file_names(tmp_path: Path, name: str) -> None:
    repo = init_repo(tmp_path / "repo")
    _commit(repo, name, SOURCE, "feat: add file")
    _write(repo, name, SOURCE.replace("1", "4"))

    answer = check_diff_risk(git(repo, "diff") + "\n", repo_path=str(repo))

    assert [(f["file_path"], f["touched_symbols"]) for f in answer["modified_files"]] == [
        (name, [f"{name}::first"])
    ]


@pytest.mark.parametrize("newline", ["\r\n", "\n"])
def test_line_endings_do_not_move_symbols(tmp_path: Path, newline: str) -> None:
    repo = init_repo(tmp_path / "repo")
    git(repo, "config", "core.autocrlf", "false")
    _commit(repo, "app.py", SOURCE.replace("\n", newline), "feat: add app")
    _commit(repo, "app.py", FIXED.replace("\n", newline), "fix: wrong number")

    assert _scanned_symbols(repo, "app.py") == ["app.py::second"]

    _write(repo, "app.py", EDITED.replace("\n", newline))
    assert _checked_symbols(repo) == {"app.py": ("app.py::first",)}


@pytest.mark.parametrize("char", ["\f", "\v", "\x1c", "\x85", "\u2028", "\r"])
def test_only_newlines_count_as_line_breaks(tmp_path: Path, char: str) -> None:
    """Git counts `\\n` only. Python's `splitlines` also splits at form feeds and others."""
    source = f'NOTE = """{char}\n{char}{char}{char}"""\n\n' + SOURCE
    repo = init_repo(tmp_path / "repo")
    git(repo, "config", "core.autocrlf", "false")
    _commit(repo, "app.py", source, "feat: add app")
    changed = source.replace("return 1", f'return "{char}+ 1"').replace("return 2", "return 3")
    _write(repo, "app.py", changed)

    assert _checked_symbols(repo) == {"app.py": ("app.py::first", "app.py::second")}

    git(repo, "commit", "-am", "fix: wrong numbers")
    assert sorted(_scanned_symbols(repo, "app.py")) == ["app.py::first", "app.py::second"]


@pytest.mark.parametrize(
    "setting",
    [
        ("diff.noprefix", "true"),
        ("diff.mnemonicPrefix", "true"),
        ("diff.dstPrefix", "after/"),
        ("diff.external", "echo"),
        ("diff.interHunkContext", "20"),
        ("core.quotePath", "true"),
        ("color.ui", "always"),
        ("i18n.logOutputEncoding", "ISO-8859-1"),
    ],
    ids=lambda s: s[0],
)
def test_git_settings_do_not_change_the_result(tmp_path: Path, setting: tuple[str, str]) -> None:
    repo = init_repo(tmp_path / "repo")
    git(repo, "config", *setting)
    _commit(repo, "a/café.py", SOURCE, "feat: add file")
    _commit(repo, "a/café.py", FIXED, "fix: wrong number in café")

    assert _scanned_symbols(repo, "a/café.py") == ["a/café.py::second"]
    with ScarStore(repo / DEFAULT_DB_RELATIVE_PATH) as store:
        summaries = [s.invariant.summary for s in store.get_invariants_for_file("a/café.py")]
    assert summaries == ["fix: wrong number in café"]

    _write(repo, "a/café.py", EDITED)
    assert _checked_symbols(repo) == {"a/café.py": ("a/café.py::first",)}


def test_a_textconv_filter_does_not_change_the_result(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    git(repo, "config", "diff.upper.textconv", "wc -l <")
    _commit(repo, ".gitattributes", "*.py diff=upper\n", "chore: add attributes")
    _commit(repo, "app.py", SOURCE, "feat: add app")
    _commit(repo, "app.py", FIXED, "fix: wrong number")

    assert _scanned_symbols(repo, "app.py") == ["app.py::second"]


def test_a_top_level_folder_named_like_a_prefix_is_kept() -> None:
    diff = "diff --git a/b/app.py b/b/app.py\n--- a/b/app.py\n+++ b/b/app.py\n@@ -1 +1 @@\n-x\n+y\n"

    assert list(parse_multi_file_diff(diff)) == ["b/app.py"]


def test_a_folder_named_like_the_second_prefix_does_not_cut_the_name() -> None:
    diff = "diff --git a/x b/y.bin b/x b/y.bin\nBinary files a/x b/y.bin and b/x b/y.bin differ\n"

    assert list(parse_multi_file_diff(diff)) == ["x b/y.bin"]


@pytest.mark.parametrize(
    ("setting", "name"),
    [("diff.noprefix", "app.py"), ("diff.noprefix", "b/app.py"), ("diff.mnemonicPrefix", "app.py")],
)
def test_mcp_reads_diffs_made_with_other_prefixes(tmp_path: Path, setting: str, name: str) -> None:
    repo = init_repo(tmp_path / "repo")
    git(repo, "config", setting, "true")
    _commit(repo, name, SOURCE, "feat: add app")
    _write(repo, name, SOURCE.replace("1", "4"))

    answer = check_diff_risk(git(repo, "diff") + "\n", repo_path=str(repo))

    assert [(f["file_path"], f["touched_symbols"]) for f in answer["modified_files"]] == [
        (name, [f"{name}::first"])
    ]


def test_the_first_commit_is_anchored_even_if_git_hides_its_diff(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    git(repo, "config", "log.showRoot", "false")
    _commit(repo, "app.py", SOURCE, "fix: import app from the old repository")

    assert sorted(_scanned_symbols(repo, "app.py")) == ["app.py::first", "app.py::second"]
