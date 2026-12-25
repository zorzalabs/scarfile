"""Files and authors that must not produce scars."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_files, init_repo

from scarfile.git_miner import mine_repository
from scarfile.noise import skipped_file_kind


@pytest.mark.parametrize(
    "path",
    ["go.sum", "go.mod", "web/package-lock.json", "Cargo.lock", "uv.lock", "ios/Package.resolved"],
)
def test_lock_files_are_skipped(path: str) -> None:
    assert skipped_file_kind(path) == "lock file"


@pytest.mark.parametrize("path", ["CHANGELOG.md", "CHANGES", "docs/changes.rst", "HISTORY.txt"])
def test_changelogs_are_skipped(path: str) -> None:
    assert skipped_file_kind(path) == "changelog"


@pytest.mark.parametrize(
    "path",
    ["vendor/github.com/pkg/errors/errors.go", "web/node_modules/a/index.js", "third_party/z.c"],
)
def test_vendored_files_are_skipped(path: str) -> None:
    assert skipped_file_kind(path) == "vendored file"


@pytest.mark.parametrize("path", ["static/app.min.js", "css/site.min.css", "dist/app.js.map"])
def test_minified_files_are_skipped(path: str) -> None:
    assert skipped_file_kind(path) == "minified file"


@pytest.mark.parametrize(
    "path", ["src/vendor.py", "src/lock.py", "history.py", "src/changes.go", "package.json", "Cargo.toml", "a.md"]
)
def test_normal_files_are_kept(path: str) -> None:
    assert skipped_file_kind(path) is None


def test_fix_only_leaves_scars_on_real_files(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    for number in range(3):
        commit_files(
            repo,
            {
                "src/app.py": f"value = {number}\n",
                "CHANGELOG.md": f"- fix {number}\n",
                "uv.lock": f"version = {number}\n",
            },
            f"fix: handle empty value {number}",
        )

    result = mine_repository(repo)

    assert {inv.file_path for inv in result.invariants} == {"src/app.py"}
    assert {inv.signal_type for inv in result.invariants} == {"bugfix", "hotspot"}


def test_fix_for_skipped_files_and_docs_leaves_no_scar(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_files(
        repo,
        {"README.md": "Use version 2.\n", "go.sum": "v2\n"},
        "fix: wrong version in the readme",
    )

    assert mine_repository(repo).invariants == []
