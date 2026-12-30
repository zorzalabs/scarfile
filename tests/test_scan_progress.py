"""Tests for showing how far a scan is."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo
from rich.console import Console
from typer.testing import CliRunner

from scarfile import cli
from scarfile.git_miner import mine_repository

runner = CliRunner()


def _repo_with_commits(path: Path, count: int) -> Path:
    repo = init_repo(path)
    for number in range(count):
        commit_file(repo, "app.py", f"{number}\n", f"Fix crash {number}")
    return repo


@pytest.mark.parametrize(("max_commits", "total"), [(None, 3), (2, 2), (50, 3)])
def test_every_commit_counts(tmp_path: Path, max_commits: int | None, total: int) -> None:
    repo = _repo_with_commits(tmp_path / "repo", 3)
    calls: list[tuple[int, int]] = []

    mine_repository(
        repo, max_commits=max_commits, on_progress=lambda done, of: calls.append((done, of))
    )

    assert calls == [(done, total) for done in range(total)]


def test_a_terminal_shows_a_progress_bar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo_with_commits(tmp_path / "repo", 2)
    screen = io.StringIO()
    monkeypatch.setattr(cli, "err_console", Console(file=screen, force_terminal=True, width=100))

    result = runner.invoke(cli.app, ["scan", str(repo)])

    assert result.exit_code == 0
    assert "Reading git history" in screen.getvalue()
    assert "Reading git history" not in result.output


def test_a_pipe_gets_no_progress_bar(tmp_path: Path) -> None:
    repo = _repo_with_commits(tmp_path / "repo", 2)
    result = runner.invoke(cli.app, ["scan", str(repo)])
    assert result.exit_code == 0
    assert "Reading git history" not in result.output


def test_an_error_is_still_readable_in_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    screen = io.StringIO()
    monkeypatch.setattr(cli, "err_console", Console(file=screen, force_terminal=True, width=200))
    result = runner.invoke(cli.app, ["scan", str(tmp_path)])
    assert result.exit_code == 1
    assert "Not a git repository" in screen.getvalue()
