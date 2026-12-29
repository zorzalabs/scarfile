"""`scarfile check` names pinned rules whose file or symbol is gone."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_files, git, init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app
from scarfile.store import DEFAULT_RULES_RELATIVE_PATH, RuleStore

SOURCE = "class Auth:\n    def verify(self):\n        return True\n\n\ndef load():\n    return 1\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = init_repo(tmp_path / "repo")
    commit_files(path, {"auth.py": SOURCE, "notes.txt": "hello\n"}, "feat: add auth")
    return path


def _pin(repo: Path, file_path: str, symbol: str = "") -> None:
    RuleStore(repo / DEFAULT_RULES_RELATIVE_PATH).add_rule(
        file_path=file_path, symbol_id=symbol, rule="Keep it", rule_id="keep"
    )


def _check(repo: Path, *args: str) -> Result:
    return CliRunner().invoke(app, ["check", "--repo", str(repo), *args])


@pytest.mark.parametrize(
    ("file_path", "symbol"), [("auth.py", "Auth.check"), ("gone.py", ""), ("gone.py", "load")]
)
def test_a_rule_without_a_target_is_named(repo: Path, file_path: str, symbol: str) -> None:
    _pin(repo, file_path, symbol)

    result = _check(repo)

    assert result.exit_code == 0, result.output
    assert "this rule never applies" in result.stderr
    assert "scarfile unpin keep" in result.stderr


@pytest.mark.parametrize(
    ("file_path", "symbol"),
    [("auth.py", ""), ("auth.py", "Auth"), ("auth.py", "Auth.verify"), ("notes.txt", "Intro")],
)
def test_a_rule_that_can_still_apply_is_not_named(
    repo: Path, file_path: str, symbol: str
) -> None:
    _pin(repo, file_path, symbol)

    assert "never applies" not in _check(repo).stderr


def test_a_syntax_error_does_not_make_rules_look_lost(repo: Path) -> None:
    _pin(repo, "auth.py", "load")
    (repo / "auth.py").write_text(SOURCE.replace("def load():", "def load(:"), encoding="utf-8")

    assert "never applies" not in _check(repo).stderr


def test_the_staged_version_decides_with_staged(repo: Path) -> None:
    _pin(repo, "auth.py", "load")
    (repo / "auth.py").write_text(SOURCE.replace("def load", "def read"), encoding="utf-8")

    assert "never applies" not in _check(repo, "--staged").stderr
    git(repo, "add", "auth.py")
    assert "there is no auth.py::load" in _check(repo, "--staged").stderr


def test_it_does_not_fail_a_strict_check(repo: Path) -> None:
    CliRunner().invoke(app, ["scan", str(repo)])
    _pin(repo, "gone.py")

    assert _check(repo, "--strict").exit_code == 0
