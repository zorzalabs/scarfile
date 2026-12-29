"""`scarfile check --format` for scripts and CI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner, Result

from scarfile.cli import app
from scarfile.store import DEFAULT_RULES_RELATIVE_PATH, RuleStore

SOURCE = "def load(name):\n    return name\n\n\ndef save(name):\n    return name\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with a scar and a rule on `load`, a rule without a target, and a staged change."""
    path = init_repo(tmp_path / "repo")
    commit_file(path, "app.py", SOURCE, "feat: add storage")
    commit_file(path, "app.py", SOURCE.replace("name\n", "name[0]\n", 1), "fix: 100% wrong, [str]")
    CliRunner().invoke(app, ["scan", str(path)])
    rules = RuleStore(path / DEFAULT_RULES_RELATIVE_PATH)
    rules.add_rule(file_path="app.py", symbol_id="load", rule="Keep it: small,\nfast", rule_id="r1")
    rules.add_rule(file_path="gone.py", rule="Keep it", rule_id="r2")
    (path / "app.py").write_text(SOURCE.replace("name\n", "name[1]\n", 1), encoding="utf-8")
    git(path, "add", "app.py")
    return path


def _check(repo: Path, *args: str) -> Result:
    return CliRunner().invoke(app, ["check", "--staged", "--repo", str(repo), *args])


def _json(repo: Path, *args: str) -> dict[str, Any]:
    result = _check(repo, "--format", "json", *args)
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_json_has_everything_about_a_warning(repo: Path) -> None:
    data = _json(repo)

    assert data["compared"] == "staged"
    assert data["base"] is None
    assert data["scanned"] is True
    assert data["index_outdated"] is False
    assert data["modified_files"] == [
        {"file_path": "app.py", "touched_symbols": ["app.py::load"]}
    ]
    rule, scar = data["warnings"]
    assert rule | {"authored_at": ""} == {
        "kind": "pinned_rule",
        "severity": "critical",
        "signal_type": "pinned",
        "confidence": 1.0,
        "file_path": "app.py",
        "symbol_id": "app.py::load",
        "line": 2,
        "end_line": 2,
        "message": "Keep it: small,\nfast",
        "commit_hash": None,
        "rule_id": "r1",
        "authored_at": "",
    }
    assert scar["commit_hash"] == git(repo, "rev-parse", "HEAD")
    assert scar["severity"] == "low"
    assert "100% wrong, [str]" in scar["message"]
    assert [item["id"] for item in data["orphaned_rules"]] == ["r2"]


def test_json_lists_reviewed_scars_separately(repo: Path) -> None:
    commit = git(repo, "rev-parse", "HEAD")
    args = ["ack", commit, "app.py::load", "--reason", "ok", "--repo", str(repo)]
    assert CliRunner().invoke(app, args).exit_code == 0

    data = _json(repo)

    assert [warning["kind"] for warning in data["warnings"]] == ["pinned_rule"]
    assert [warning["commit_hash"] for warning in data["reviewed"]] == [commit]


def test_json_without_changes_or_index_is_still_json(tmp_path: Path) -> None:
    data = _json(init_repo(tmp_path / "empty"))

    assert data["scanned"] is False
    assert data["warnings"] == data["modified_files"] == []


def test_json_of_a_branch_names_its_base(repo: Path) -> None:
    result = CliRunner().invoke(
        app, ["check", "--base", "main", "--format", "json", "--repo", str(repo)]
    )

    data = json.loads(result.stdout)
    assert (data["compared"], data["base"]) == ("branch", "main")


@pytest.mark.parametrize("output_format", ["text", "json", "github"])
def test_the_format_does_not_change_the_exit_code(repo: Path, output_format: str) -> None:
    assert _check(repo, "--strict", "--format", output_format).exit_code == 1
    git(repo, "reset", "-q", "--hard")
    assert _check(repo, "--strict", "--format", output_format).exit_code == 0
    no_index = ["--db", str(repo / "missing.db")]
    assert _check(repo, "--strict", "--format", output_format, *no_index).exit_code == 3


def test_github_gets_one_annotation_for_each_place(repo: Path) -> None:
    commit = git(repo, "rev-parse", "--short=8", "HEAD")

    result = _check(repo, "--format", "github")

    place, orphan, summary = result.stdout.splitlines()
    properties, message = place.removeprefix("::warning ").split("::", 1)
    assert properties == (
        "file=app.py,line=2,endLine=2,title=load broke before and has a pinned rule"
    )
    rule, scar = message.split("%0A", 1)[0], message.rsplit("%0A", 1)[1]
    assert rule == "Rule: Keep it: small,"
    assert scar.startswith(f"{commit} (bugfix, ")
    assert "100%25 wrong, [str]" in scar
    assert orphan.startswith("::notice file=.scarfile/rules.json,title=")
    assert summary == "scarfile: 2 warning(s), 0 reviewed, in 1 modified file(s)."


def test_github_shows_errors_only_for_what_fails(repo: Path) -> None:
    RuleStore(repo / DEFAULT_RULES_RELATIVE_PATH).remove_rule("r1")

    assert "::warning file=app.py" in _check(repo, "--format", "github").stdout
    assert "::error file=app.py" in _check(repo, "--format", "github", "--strict").stdout
    relaxed = _check(repo, "--format", "github", "--strict", "--min-severity", "high")
    assert "::warning file=app.py" in relaxed.stdout


def test_github_escapes_file_names(repo: Path) -> None:
    git(repo, "mv", "app.py", "a,b.py")

    assert "file=a%2Cb.py,line=2" in _check(repo, "--format", "github").stdout


def test_github_says_that_there_is_no_index(repo: Path) -> None:
    result = _check(repo, "--format", "github", "--db", str(repo / "missing.db"))

    assert "::warning title=scarfile has no index::" in result.stdout
