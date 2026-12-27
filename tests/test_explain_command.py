"""`scarfile explain` as people and scripts run it."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from rich.console import Console
from typer.testing import CliRunner, Result

from scarfile import cli
from scarfile.cli import app

LONG_TITLE = "fix: keep the spaces around names, because the export needs them and the import can't guess"

SOURCE = """class Store:
    def load(self, name):
        return name

    def save(self, name):
        return name


def helper():
    return 1
"""


@pytest.fixture(scope="module")
def scanned_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = init_repo(tmp_path_factory.mktemp("explain") / "repo")
    commit_file(path, "src/store.py", SOURCE, "feat: add store")
    fixed = SOURCE.replace("return name", "return str(name)", 1)
    commit_file(path, "src/store.py", fixed, LONG_TITLE, body="The export broke in 2.1.\n\nRefs #7")
    commit_file(path, "notes.txt", "hello\n", "feat: add notes")
    assert CliRunner().invoke(app, ["scan", str(path)]).exit_code == 0
    return path


@pytest.fixture
def repo(scanned_repo: Path, tmp_path: Path) -> Path:
    """A scanned repository with one fix, in `Store.load`."""
    return Path(shutil.copytree(scanned_repo, tmp_path / "repo"))


def explain(repo: Path, *args: str, env: dict[str, str] | None = None) -> Result:
    return CliRunner().invoke(app, ["explain", *args, "--repo", str(repo)], env=env)


def test_piped_output_keeps_each_scar_on_one_line(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("COLUMNS", raising=False)

    lines = explain(repo, "src/store.py").output.splitlines()

    assert any(line.endswith(LONG_TITLE) for line in lines)
    assert not any(line != line.rstrip() for line in lines)


def test_a_terminal_wraps_long_titles(repo: Path) -> None:
    output = explain(repo, "src/store.py", env={"COLUMNS": "80"}).output

    assert max(map(len, output.splitlines())) <= 80
    assert " ".join(output.split()).count(LONG_TITLE) == 1


@pytest.mark.parametrize("no_color", [True, False])
def test_colors_can_be_turned_off(
    repo: Path, monkeypatch: pytest.MonkeyPatch, no_color: bool
) -> None:
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    else:
        monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(cli, "console", Console(force_terminal=True, legacy_windows=False))

    output = explain(repo, "src/store.py").output

    # 32 is green, for the low risk. Bold and dim aren't colors.
    assert ("32m" in output) is not no_color


def test_an_up_to_date_index_is_not_mentioned(repo: Path) -> None:
    assert explain(repo, "src/store.py").stderr == ""


def test_explain_says_how_far_the_index_is_behind(repo: Path) -> None:
    commit_file(repo, "notes.txt", "1\n", "feat: more notes")
    assert "it's 1 commit behind" in explain(repo, "src/store.py").stderr

    git(repo, "checkout", "-q", "-b", "side", "HEAD~1")
    commit_file(repo, "side.txt", "1\n", "feat: side")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")

    # The merge and both commits it doesn't know.
    result = explain(repo, "src/store.py")
    assert "it's 3 commits behind" in result.stderr
    assert "scarfile scan" in result.stderr
    assert result.exit_code == 0


def test_explain_says_when_the_index_is_about_another_history(repo: Path) -> None:
    git(repo, "checkout", "-q", "--orphan", "fresh")
    git(repo, "commit", "-q", "-m", "Start over")

    assert "none of the latest commits are in it" in explain(repo, "src/store.py").stderr


def test_rules_are_shown_without_an_index_but_it_says_so(repo: Path) -> None:
    CliRunner().invoke(app, ["pin", "src/store.py", "Keep names", "--repo", str(repo)])
    (repo / ".scarfile" / "scarfile.db").unlink()

    result = explain(repo, "src/store.py")

    assert result.exit_code == 0
    assert "Keep names" in result.stdout
    assert "Only pinned rules are shown" in result.stderr
    assert "scanned" not in result.stdout
