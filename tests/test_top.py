"""`scarfile top`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from click.testing import Result
from git_helpers import commit_files, init_repo
from typer.testing import CliRunner

from scarfile.cli import app


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A scanned repository. `api/a.py::run` broke lately, `core.py` three years ago."""
    path = init_repo(tmp_path_factory.mktemp("top") / "repo")
    history = [
        (1200, "feat: start", {"api/a.py": "def run():\n    return 0\n", "core.py": "x = 0\n"}),
        (1100, 'Revert "faster core"', {"core.py": "x = 1\n"}),
        (40, "fix: wrong result", {"api/a.py": "def run():\n    return 1\n"}),
        (5, "fix: wrong result again", {"api/a.py": "def run():\n    return 2\n"}),
        (4, "fix: stale [cache]", {"api_b.py": "y = 1\n"}),
    ]
    for days, message, files in history:
        date = (datetime.now(UTC) - timedelta(days=days)).isoformat()
        dates = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        commit_files(path, files, message, env_extra=dates)
    CliRunner().invoke(app, ["scan", str(path)])
    return path


def top(repo: Path, *options: str) -> Result:
    env = {"COLUMNS": "160"}
    return CliRunner().invoke(app, ["top", "--repo", str(repo), *options], env=env)


def test_lists_the_most_fragile_places_with_a_reason(repo: Path) -> None:
    result = top(repo)

    assert result.exit_code == 0
    assert "3 of 3" in result.output
    order = [result.output.index(name) for name in ("api/a.py::run", "api_b.py", "core.py")]
    assert order == sorted(order)
    assert "2 bugfixes" in result.output
    assert "fix: wrong result again" in result.output
    assert "stale [cache]" in result.output


def test_limit(repo: Path) -> None:
    result = top(repo, "--limit", "1")

    assert "1 of 3" in result.output
    assert "core.py" not in result.output


@pytest.mark.parametrize("path", ["api", "api/", "api/a.py"])
def test_path_is_a_directory_or_file(repo: Path, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    monkeypatch.chdir(repo)
    output = top(repo, "--path", path).output

    assert "api/a.py::run" in output
    assert "api_b.py" not in output
    assert "core.py" not in output


def test_path_is_relative_to_the_current_directory(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(repo / "api")

    assert "1 of 1" in top(repo, "--path", ".").output
    assert "3 of 3" in top(repo, "--path", "..").output


@pytest.mark.parametrize(("since", "count"), [("10d", 2), ("2w", 2), ("6m", 2), ("9y", 3)])
def test_since_an_age(repo: Path, since: str, count: int) -> None:
    assert f"{count} of {count}" in top(repo, "--since", since).output


def test_since_leaves_older_scars_out_of_the_reason(repo: Path) -> None:
    assert "2 bugfixes" not in top(repo, "--since", "10d").output


def test_since_a_date(repo: Path) -> None:
    date = (datetime.now(UTC) - timedelta(days=100)).strftime("%Y-%m-%d")

    assert "2 of 2" in top(repo, "--since", date).output
    assert "No scars found" in top(repo, "--since", "2999-01-01").output


@pytest.mark.parametrize("since", ["yesterday", "2026-13-01", "99999y", "5"])
def test_since_explains_what_it_takes(repo: Path, since: str) -> None:
    result = top(repo, "--since", since)

    assert result.exit_code == 2
    assert "90d" in result.output


def test_without_an_index_it_asks_for_a_scan(tmp_path: Path) -> None:
    result = top(init_repo(tmp_path / "new"))

    assert result.exit_code == 1
    assert "scarfile scan" in result.output
    assert not (tmp_path / "new" / ".scarfile").exists()
