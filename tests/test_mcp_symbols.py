"""`check_symbol_invariants` says the same about a file or symbol as `scarfile explain`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from mcp.server.mcpserver.exceptions import ToolError
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import check_symbol_invariants

SOURCE = """\
class Box:
    size = 1

    def load(self):
        return 2

    def save(self):
        return 3


def helper():
    return 4
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository where `Box`, `Box.load` and `Box.save` each had a fix."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add box")
    content = SOURCE
    for number, name in enumerate(["size", "load", "save"], start=1):
        content = content.replace(str(number), f"{number}0", 1)
        commit_file(path, "app.py", content, f"fix: wrong {name}")
    CliRunner().invoke(app, ["pin", "app.py", "Keep it small", "--repo", str(path)])
    CliRunner().invoke(app, ["scan", str(path)])
    return path


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        (None, {"size", "load", "save"}),
        ("Box", {"size", "load", "save"}),
        ("Box.load", {"size", "load"}),
        ("app.py::Box.load", {"size", "load"}),
        ("helper", set()),
    ],
)
def test_a_class_includes_its_methods_and_a_method_its_class(
    repo: Path, symbol: str | None, expected: set[str]
) -> None:
    answer = check_symbol_invariants("app.py", symbol, repo_path=str(repo))

    assert {scar["summary"].removeprefix("fix: wrong ") for scar in answer["invariants"]} == expected
    # A rule for the whole file applies to everything in it.
    assert [rule["rule"] for rule in answer["pinned_rules"]] == ["Keep it small"]


@pytest.mark.parametrize("target", ["app.py", "app.py::Box", "app.py::Box.load", "app.py::helper"])
def test_the_risk_is_the_one_explain_shows(repo: Path, target: str) -> None:
    args = ["explain", target, "--format", "json", "--repo", str(repo)]
    explained = json.loads(CliRunner().invoke(app, args).stdout)["risk"]

    assert check_symbol_invariants(target, repo_path=str(repo))["risk_level"] == (explained or "none")


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("ap.py", "There is no file called ap.py. Did you mean app.py?"),
        ("app.py::Box.lod", "no symbol in app.py called Box.lod. Did you mean Box.load"),
    ],
)
def test_a_mistyped_name_is_an_error_with_suggestions(repo: Path, target: str, message: str) -> None:
    with pytest.raises(ToolError) as caught:
        check_symbol_invariants(target, repo_path=str(repo))

    assert message in str(caught.value)


def test_a_renamed_file_is_found_under_its_old_name(repo: Path) -> None:
    git(repo, "mv", "app.py", "box.py")
    git(repo, "commit", "-m", "refactor: rename app")
    CliRunner().invoke(app, ["scan", str(repo)])

    answer = check_symbol_invariants("app.py", "Box.load", repo_path=str(repo))

    assert answer["file_path"] == "box.py"
    assert len(answer["invariants"]) == 2
