"""The pre-commit hook works with the options that the README suggests."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import app

ROOT = Path(__file__).parent.parent
README_ARGS = re.findall(r"args: \[(.+?)\]", (ROOT / "README.md").read_text(encoding="utf-8"))


def _hook_command() -> list[str]:
    hooks = (ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    entry = re.search(r"^  entry: scarfile (.+)$", hooks, re.MULTILINE)
    assert entry
    return entry[1].split()


@pytest.mark.parametrize("args", README_ARGS)
def test_the_hook_blocks_a_change_to_a_fragile_function_in_a_fresh_clone(
    tmp_path: Path, args: str
) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", "def load():\n    return 1\n", "feat: add load")
    commit_file(repo, "app.py", "def load():\n    return 2\n", "fix: race condition in load")
    (repo / "app.py").write_text("def load():\n    return 3\n", encoding="utf-8")
    git(repo, "add", "app.py")

    result = CliRunner().invoke(app, [*_hook_command(), *args.split(", "), "--repo", str(repo)])

    assert result.exit_code == 1, result.output
    assert "app.py::load" in result.output


def test_the_readme_has_an_example() -> None:
    assert "--scan-if-missing" in README_ARGS
