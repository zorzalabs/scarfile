"""Every command and MCP tool shows the most important scar first."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from git_helpers import commit_files, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import app
from scarfile.mcp_server import (
    check_diff_risk,
    check_symbol_invariants,
    search_repo_scars,
)
from scarfile.store import DEFAULT_DB_RELATIVE_PATH, ScarStore

SOURCE = """def load(name):
    return name


def save(name):
    return name
"""


def commit_days_ago(repo: Path, files: dict[str, str], message: str, days: int) -> str:
    date = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    dates = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    return commit_files(repo, files, message, env_extra=dates)


@pytest.fixture(scope="module")
def scanned_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = init_repo(tmp_path_factory.mktemp("ranked") / "repo")
    loaded = SOURCE.replace("return name", "return name.strip()", 1)
    saved = loaded.replace("return name\n", "return name.lower()\n")
    commit_days_ago(path, {"app.py": SOURCE}, "feat: add app", 2001)
    commit_days_ago(path, {"app.py": loaded}, 'Revert "keep spaces"', 2000)
    commit_days_ago(path, {"app.py": saved}, "fix: ignore case", 10)
    CliRunner().invoke(app, ["scan", str(path)])
    # Touch both functions, for the commands that look at a diff.
    (path / "app.py").write_text(saved.replace("return", "return  "), encoding="utf-8")
    return path


@pytest.fixture
def repo(scanned_repo: Path, tmp_path: Path) -> Path:
    """A scanned repository with an old revert in `load` and a recent fix in `save`."""
    return Path(shutil.copytree(scanned_repo, tmp_path / "repo"))


@pytest.fixture(autouse=True)
def wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep commit titles on one line. The default width differs between systems."""
    monkeypatch.setenv("COLUMNS", "200")


def positions(output: str) -> tuple[int, int]:
    return output.index("ignore case"), output.index("keep spaces")


@pytest.mark.parametrize("options", [[], ["--query", "app"]])
def test_explain_shows_the_most_important_scar_first(repo: Path, options: list[str]) -> None:
    result = CliRunner().invoke(app, ["explain", "app.py", "--repo", str(repo), *options])

    recent_fix, old_revert = positions(result.output)
    assert recent_fix < old_revert


def test_check_shows_the_most_important_scar_first(repo: Path) -> None:
    result = CliRunner().invoke(app, ["check", "--repo", str(repo)])

    recent_fix, old_revert = positions(result.output)
    assert recent_fix < old_revert


def test_check_orders_scars_across_files_after_pinned_rules(repo: Path) -> None:
    first, second = "def a():\n    return 1\n", "def a():\n    return 2\n"
    commit_days_ago(repo, {"zoo.py": first}, "feat: add zoo", 3)
    commit_days_ago(repo, {"zoo.py": second}, 'Revert "drop the zoo"', 2)
    CliRunner().invoke(app, ["scan", str(repo)])
    CliRunner().invoke(app, ["pin", "zoo.py", "Feed the animals", "--repo", str(repo)])
    (repo / "zoo.py").write_text(first, encoding="utf-8")

    output = CliRunner().invoke(app, ["check", "--repo", str(repo)]).output

    order = [output.index(text) for text in ("Feed the", "drop the zoo", "ignore case")]
    assert order == sorted(order)


def test_mcp_tools_return_the_most_important_scar_first(repo: Path) -> None:
    diff = git(repo, "diff") + "\n"
    answers = [
        check_symbol_invariants("app.py", repo_path=str(repo))["invariants"],
        check_diff_risk(diff, repo_path=str(repo))["warnings"],
        search_repo_scars("app", repo_path=str(repo))["invariants"],
    ]

    for scars in answers:
        assert [scar["signal_type"] for scar in scars] == ["bugfix", "revert"]


def test_risk_level_is_what_explain_says_about_the_most_fragile_place(repo: Path) -> None:
    def explained(symbol: str) -> str:
        args = ["explain", f"app.py::{symbol}", "--format", "json", "--repo", str(repo)]
        return json.loads(CliRunner().invoke(app, args).stdout)["risk"]

    assert [explained("load"), explained("save")] == ["low", "low"]
    assert check_diff_risk(repo_path=str(repo))["risk_level"] == "low"

    commit_days_ago(repo, {"app.py": SOURCE}, 'Revert "ignore case"', 1)
    CliRunner().invoke(app, ["scan", str(repo)])
    (repo / "app.py").write_text(SOURCE.replace("return", "return  "), encoding="utf-8")

    assert explained("save") == "high"
    assert check_diff_risk(repo_path=str(repo))["risk_level"] == "high"


def test_diff_with_a_leading_dot_in_its_paths_still_finds_scars(repo: Path) -> None:
    diff = git(repo, "diff").replace("/app.py", "/./app.py") + "\n"

    assert check_diff_risk(diff, repo_path=str(repo))["warning_count"] == 2


def test_the_index_knows_how_many_places_a_commit_changed(tmp_path: Path) -> None:
    path = init_repo(tmp_path / "wide")
    commit_days_ago(path, {"app.py": SOURCE, "b.txt": "1"}, "feat: add app", 2)
    changed = SOURCE.replace("return name", "return str(name)")
    commit_days_ago(path, {"app.py": changed, "b.txt": "2"}, "fix: accept numbers", 1)
    CliRunner().invoke(app, ["scan", str(path)])

    with ScarStore(path / DEFAULT_DB_RELATIVE_PATH) as store:
        found = [
            *store.get_invariants_for_file("app.py"),
            *store.search_invariants("numbers"),
            *store.get_all_invariants(),
        ]

    assert len(found) == 8
    assert {detail.commit_spread for detail in found} == {3}


def test_scan_lists_the_most_fragile_files_and_symbols(repo: Path) -> None:
    output = CliRunner().invoke(app, ["scan", str(repo)]).output
    files, symbols = output.split("Most Fragile Symbols")

    assert "1 revert, 1 bugfix" in files.split("Most Fragile Files")[1]
    assert symbols.index("::save") < symbols.index("::load")


def test_scan_shows_no_symbols_table_without_symbols(tmp_path: Path) -> None:
    path = init_repo(tmp_path / "plain")
    commit_days_ago(path, {"data.txt": "1"}, "feat: add data", 2)
    commit_days_ago(path, {"data.cfg": "1"}, "fix: add missing config", 1)

    output = CliRunner().invoke(app, ["scan", str(path)]).output

    assert "Most Fragile Files" in output
    assert "Most Fragile Symbols" not in output


@pytest.mark.parametrize("command", [["explain", "app.py"], ["check"], ["top"]])
def test_a_long_half_life_puts_the_old_revert_first(repo: Path, command: list[str]) -> None:
    command = [*command, "--repo", str(repo), "--half-life", "3650"]
    recent_fix, old_revert = positions(CliRunner().invoke(app, command).output)

    assert old_revert < recent_fix


def test_scan_takes_a_half_life(repo: Path) -> None:
    output = CliRunner().invoke(app, ["scan", str(repo), "--half-life", "3650"]).output
    symbols = output.split("Most Fragile Symbols")[1]

    assert symbols.index("::load") < symbols.index("::save")


def test_scores_are_shown_on_request(repo: Path) -> None:
    def run(*command: str) -> str:
        return CliRunner().invoke(app, [*command, "--repo", str(repo)]).output

    assert "severity 0.30 × confidence 0.80" in run("explain", "app.py", "--scores")
    assert "severity" not in run("explain", "app.py")
    assert "0.23" in run("top", "--scores")
    assert "Score" not in run("top")


def test_explain_folds_unless_asked_for_everything(tmp_path: Path) -> None:
    path = init_repo(tmp_path / "busy")
    for number in range(4):
        commit_days_ago(path, {"app.py": SOURCE.replace("name\n", f"name + {number}\n", 1)},
                        f"fix: case {number}", 10 - number)
    CliRunner().invoke(app, ["scan", str(path)])

    def shown(*options: str) -> int:
        command = ["explain", "app.py", "load", "--repo", str(path), *options]
        return CliRunner().invoke(app, command).output.count("fix: case")

    assert shown("--limit", "2") == 2
    assert shown() == shown("--limit", "2", "--all") == 4
