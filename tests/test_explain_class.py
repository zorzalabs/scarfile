"""Explaining a class includes what broke in its methods."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from git_helpers import commit_file, init_repo
from typer.testing import CliRunner

from scarfile.cli import app

SOURCE = """\
class Box:
    size = 1

    def load(self):
        return 2

    def save(self):
        return 3


def load():
    return 4
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository where the class, both of its methods and a function each had a fix."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add box")
    content = SOURCE
    for number, name in enumerate(["the size", "Box.load", "Box.save", "load"], start=1):
        content = content.replace(str(number), f"{number}0", 1)
        commit_file(path, "app.py", content, f"fix: wrong number in {name}")
    for target in ("app.py::Box.load", "app.py::load"):
        CliRunner().invoke(app, ["pin", target, f"Keep {target}", "--repo", str(path)])
    CliRunner().invoke(app, ["scan", str(path)])
    return path


def _explain(repo: Path, target: str) -> dict[str, Any]:
    result = CliRunner().invoke(app, ["explain", target, "--format", "json", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_a_class_has_its_own_scars_and_those_of_its_methods(repo: Path) -> None:
    report = _explain(repo, "app.py::Box")

    assert report["break_count"] == 3
    assert {place["symbol_id"] for place in report["places"]} == {
        "app.py::Box",
        "app.py::Box.load",
        "app.py::Box.save",
    }
    assert [rule["symbol_id"] for rule in report["pinned_rules"]] == ["app.py::Box.load"]


def test_a_method_has_only_its_own_scars(repo: Path) -> None:
    report = _explain(repo, "app.py::Box.load")

    assert [place["symbol_id"] for place in report["places"]] == ["app.py::Box.load"]


def test_an_overloaded_method_belongs_to_its_class(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "java")
    source = "class A {\n  void run(int a) { one(); }\n  void run(String a) { two(); }\n}\n"
    commit_file(repo, "A.java", source, "feat: add A")
    commit_file(repo, "A.java", source.replace("one", "three"), "fix: wrong call")
    CliRunner().invoke(app, ["scan", str(repo)])

    report = _explain(repo, "A.java::A")

    assert [place["symbol_id"] for place in report["places"]] == ["A.java::A.run(int)"]
