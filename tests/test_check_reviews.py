"""Reviewed scars don't block a commit until the code changes again."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.checker import CheckResult, check_repository
from scarfile.cli import app
from scarfile.reviews import (
    DEFAULT_REVIEWS_RELATIVE_PATH,
    Review,
    ReviewStore,
    fingerprint,
)

SOURCE = "def load(name):\n    return name\n\n\ndef save(name):\n    return name\n"
FIXED = SOURCE.replace("return name", "return name.strip()", 1)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A scanned repository with one scar on `load`, and a staged change to it."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add storage")
    commit_file(path, "app.py", FIXED, "fix: names with spaces")
    CliRunner().invoke(app, ["scan", str(path)])
    _stage(path, "app.py", FIXED.replace("strip()", "strip().lower()"))
    return path


def _stage(repo: Path, rel_path: str, content: str) -> None:
    (repo / rel_path).write_text(content, encoding="utf-8")
    git(repo, "add", rel_path)


def _check(repo: Path) -> CheckResult:
    return check_repository(repo, staged=True)


def _review(repo: Path, file_path: str = "app.py") -> None:
    """Mark every scar of the staged change as reviewed."""
    source = (repo / file_path).read_text(encoding="utf-8")
    ReviewStore(repo / DEFAULT_REVIEWS_RELATIVE_PATH).add(
        Review(
            commit_hash=warning.commit_hash,
            file_path=warning.file_path,
            symbol_id=warning.symbol_id,
            fingerprint=fingerprint(source, warning.file_path, warning.symbol_id),
            reason="Names were lower case already",
            created_at="2026-12-29T10:00:00+00:00",
        )
        for warning in _check(repo).warnings
    )


def test_a_reviewed_scar_does_not_block(repo: Path) -> None:
    assert _check(repo).has_warnings
    _review(repo)

    result = _check(repo)
    printed = CliRunner().invoke(app, ["check", "--staged", "--strict", "--repo", str(repo)])

    assert not result.has_warnings
    assert [warning.symbol_id for warning in result.reviewed] == ["app.py::load"]
    assert printed.exit_code == 0, printed.output
    assert "1 reviewed scar(s) not shown" in printed.output


def test_the_scar_is_back_when_the_function_changes_again(repo: Path) -> None:
    _review(repo)
    _stage(repo, "app.py", FIXED.replace("strip()", "upper()"))

    result = _check(repo)

    assert [warning.symbol_id for warning in result.warnings] == ["app.py::load"]
    assert result.reviewed == ()


def test_changing_another_function_keeps_the_review(repo: Path) -> None:
    _review(repo)
    source = (repo / "app.py").read_text(encoding="utf-8")
    _stage(repo, "app.py", "import os\n\n\n" + source.replace("return name\n", "return None\n"))

    assert len(_check(repo).reviewed) == 1


def test_a_new_scar_in_a_reviewed_function_still_blocks(repo: Path) -> None:
    _review(repo)
    staged = (repo / "app.py").read_text(encoding="utf-8")
    _stage(repo, "app.py", FIXED)
    commit_file(repo, "app.py", FIXED.replace("strip()", "strip('/')"), "fix: slashes in names")
    CliRunner().invoke(app, ["scan", str(repo)])
    _stage(repo, "app.py", staged)

    result = _check(repo)

    assert ["slashes" in warning.message for warning in result.warnings] == [True]
    assert len(result.reviewed) == 1


def test_a_review_follows_a_renamed_file(repo: Path) -> None:
    _review(repo)
    git(repo, "mv", "app.py", "storage.py")

    result = _check(repo)

    assert not result.has_warnings
    assert [warning.symbol_id for warning in result.reviewed] == ["storage.py::load"]


def test_pinned_rules_are_never_reviewed(repo: Path) -> None:
    CliRunner().invoke(app, ["pin", "app.py::load", "Keep the name", "--repo", str(repo)])
    _review(repo)

    assert [warning.kind for warning in _check(repo).warnings] == ["pinned_rule"]
