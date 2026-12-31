"""`check_diff_risk` sees what `scarfile check` sees."""

from __future__ import annotations

from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from mcp.server.mcpserver.exceptions import ToolError
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import check_diff_risk

SOURCE = "def load():\n    return 1\n\n\ndef save():\n    return 2\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A scanned repository with one bugfix in `load` and one in `save`."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add app")
    commit_file(path, "app.py", SOURCE.replace("1", "10"), "fix: load the right number")
    content = SOURCE.replace("1", "10").replace("2", "20")
    commit_file(path, "app.py", content, "fix: save the right number")
    CliRunner().invoke(app, ["scan", str(path)])
    return path


def _edit(repo: Path, old: str, new: str) -> None:
    path = repo / "app.py"
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def test_a_reviewed_scar_is_counted_but_not_listed(repo: Path) -> None:
    _edit(repo, "10", "11")
    diff = git(repo, "diff") + "\n"
    [warning] = check_diff_risk(diff, repo_path=str(repo))["warnings"]
    reviewed = CliRunner().invoke(
        app, ["ack", warning["commit_hash"], "app.py::load", "--reason", "ok", "--repo", str(repo)]
    )
    assert reviewed.exit_code == 0, reviewed.output

    answer = check_diff_risk(diff, repo_path=str(repo))

    assert (answer["warnings"], answer["reviewed_count"]) == ([], 1)
    _edit(repo, "11", "12")
    assert check_diff_risk(git(repo, "diff") + "\n", repo_path=str(repo))["warning_count"] == 1


def test_a_file_renamed_in_the_diff_keeps_its_scars(repo: Path) -> None:
    git(repo, "mv", "app.py", "store.py")
    (repo / "store.py").write_text(SOURCE.replace("1", "11").replace("2", "20"), encoding="utf-8")
    diff = git(repo, "diff", "HEAD", "-M") + "\n"

    answer = check_diff_risk(diff, repo_path=str(repo))

    assert [warning["symbol_id"] for warning in answer["warnings"]] == ["store.py::load"]


def _symbols(repo: Path, **options: bool) -> list[str]:
    answer = check_diff_risk(repo_path=str(repo), **options)
    return sorted({warning["symbol_id"] for warning in answer["warnings"]})


def test_without_a_diff_it_reads_everything_that_is_not_committed(repo: Path) -> None:
    assert _symbols(repo) == []

    _edit(repo, "10", "11")
    git(repo, "add", "app.py")
    _edit(repo, "20", "21")

    assert _symbols(repo) == ["app.py::load", "app.py::save"]
    assert _symbols(repo, staged=True) == ["app.py::load"]


def test_an_empty_diff_does_not_fall_back_to_the_working_tree(repo: Path) -> None:
    _edit(repo, "10", "11")

    assert check_diff_risk("", repo_path=str(repo))["modified_files"] == []


def test_a_repository_without_commits_has_no_risk(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "empty")
    (repo / "app.py").write_text(SOURCE, encoding="utf-8")
    git(repo, "add", "app.py")

    assert check_diff_risk(repo_path=str(repo))["warnings"] == []


def test_a_diff_and_staged_exclude_each_other(repo: Path) -> None:
    with pytest.raises(ToolError, match="not both"):
        check_diff_risk("", staged=True, repo_path=str(repo))
