"""Text from users and from git is printed as it is, never read as Rich markup."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app

# The first disappears when read as markup, the second crashes, the third becomes an emoji.
TRICKY = ["[str]", "[/api]", ":bug:"]


@pytest.fixture(params=TRICKY)
def text(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", "x = 1\n", "feat: add app")
    return path


def _run(repo: Path, *args: str) -> Result:
    result = CliRunner().invoke(app, [*args, "--repo", str(repo)], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return result


def _scan(repo: Path) -> Result:
    result = CliRunner().invoke(app, ["scan", str(repo)], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return result


def test_pin_shows_the_rule_as_written(repo: Path, text: str) -> None:
    assert f"Return {text} here" in _run(repo, "pin", "app.py", f"Return {text} here").output


def test_pin_shows_the_symbol_as_written(repo: Path, text: str) -> None:
    assert f"app.py::get{text}" in _run(repo, "pin", f"app.py::get{text}", "Keep it").output


def test_rules_shows_rules_as_written(repo: Path, text: str) -> None:
    _run(repo, "pin", f"app.py::get{text}", f"Return {text} here")

    output = _run(repo, "rules").output

    assert f"Return {text} here" in output
    assert f"app.py::get{text}" in output


def test_explain_shows_commit_titles_and_rules_as_written(repo: Path, text: str) -> None:
    commit_file(repo, "app.py", "x = 2\n", f"fix: crash in {text} parser")
    _scan(repo)
    _run(repo, "pin", "app.py", f"Return {text} here")

    output = _run(repo, "explain", "app.py").output

    assert f"fix: crash in {text} parser" in output
    assert f"Return {text} here" in output


def test_explain_shows_the_file_name_as_written(repo: Path, text: str) -> None:
    name = f"get{text}.py".replace("/", "")
    _scan(repo)
    unknown = CliRunner().invoke(app, ["explain", name, "--repo", str(repo)])
    assert unknown.exit_code == 1
    assert name in unknown.stderr

    _run(repo, "pin", name, "Keep it")
    output = _run(repo, "explain", name).output
    assert output.startswith(name)
    assert "Keep it" in output


def test_check_shows_commit_titles_and_rules_as_written(repo: Path, text: str) -> None:
    commit_file(repo, "app.py", "x = 2\n", f"fix: crash in {text} parser")
    _scan(repo)
    _run(repo, "pin", "app.py", f"Return {text} here")
    (repo / "app.py").write_text("x = 3\n", encoding="utf-8")

    output = _run(repo, "check").output

    assert f"fix: crash in {text} parser" in output
    assert f"Return {text} here" in output


def test_scan_shows_paths_as_written(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo[red]")
    commit_file(repo, "pages/[slug].tsx", "export const a = 1;\n", "feat: add page")
    commit_file(repo, "pages/[slug].tsx", "export const a = 2;\n", "fix: crash on empty slug")

    output = _scan(repo).output.replace("\n", "")

    assert "repo[red]" in output
    assert "pages/[slug].tsx" in output


@pytest.mark.parametrize("command", [["rules"], ["check"], ["pin", "a.py", "x"], ["explain", "a.py"]])
def test_errors_show_paths_as_written(tmp_path: Path, command: list[str]) -> None:
    missing = tmp_path / "missing[bold]"

    result = CliRunner().invoke(app, [*command, "--repo", str(missing)], env={"COLUMNS": "400"})

    assert result.exit_code == 1
    assert "missing[bold]" in result.stderr
