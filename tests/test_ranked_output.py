"""Every command and MCP tool shows the most important scar first."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from git_helpers import commit_files, init_repo
from typer.testing import CliRunner

from scarfile.cli import app

SOURCE = """def load(name):
    return name


def save(name):
    return name
"""


def commit_days_ago(repo: Path, files: dict[str, str], message: str, days: int) -> str:
    date = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    dates = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    return commit_files(repo, files, message, env_extra=dates)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A scanned repository with an old revert in `load` and a recent fix in `save`."""
    path = init_repo(tmp_path / "repo")
    loaded = SOURCE.replace("return name", "return name.strip()", 1)
    saved = loaded.replace("return name\n", "return name.lower()\n")
    commit_days_ago(path, {"app.py": SOURCE}, "feat: add app", 2001)
    commit_days_ago(path, {"app.py": loaded}, 'Revert "keep spaces"', 2000)
    commit_days_ago(path, {"app.py": saved}, "fix: ignore case", 10)
    CliRunner().invoke(app, ["scan", str(path)])
    # Touch both functions, for the commands that look at a diff.
    (path / "app.py").write_text(saved.replace("return", "return  "), encoding="utf-8")
    return path


def positions(output: str) -> tuple[int, int]:
    return output.index("ignore case"), output.index("keep spaces")


@pytest.mark.parametrize("options", [[], ["--query", "app"]])
def test_explain_shows_the_most_important_scar_first(repo: Path, options: list[str]) -> None:
    result = CliRunner().invoke(app, ["explain", "app.py", "--repo", str(repo), *options])

    recent_fix, old_revert = positions(result.output)
    assert recent_fix < old_revert
