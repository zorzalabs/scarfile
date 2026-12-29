"""A shallow clone hides most scars, so scans say so."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import app


@pytest.mark.parametrize("depth", [1, None])
@pytest.mark.parametrize("command", [["scan"], ["check", "--scan-if-missing", "--repo"]])
def test_only_a_shallow_clone_gets_a_warning(
    tmp_path: Path, command: list[str], depth: int | None
) -> None:
    origin = init_repo(tmp_path / "origin")
    commit_file(origin, "app.py", "x = 1\n", "feat: add app")
    commit_file(origin, "app.py", "x = 2\n", "fix: wrong number")
    options = ["--depth", str(depth)] if depth else []
    git(tmp_path, "clone", *options, origin.as_uri(), "clone")

    result = CliRunner().invoke(app, [*command, str(tmp_path / "clone")])

    assert result.exit_code == 0, result.output
    assert ("shallow clone" in result.stderr) is (depth is not None)
