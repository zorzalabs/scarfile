"""`scarfile explain` as people and scripts run it."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from rich.console import Console
from typer.testing import CliRunner, Result

from scarfile import cli
from scarfile.cli import app
from scarfile.store import DEFAULT_DB_RELATIVE_PATH, CommitRecord, ScarStore

LONG_TITLE = "fix: keep the spaces around names, because the export needs them and the import can't guess"

SOURCE = """class Store:
    def load(self, name):
        return name

    def save(self, name):
        return name


def helper():
    return 1
"""


@pytest.fixture(scope="module")
def scanned_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = init_repo(tmp_path_factory.mktemp("explain") / "repo")
    commit_file(path, "src/store.py", SOURCE, "feat: add store")
    fixed = SOURCE.replace("return name", "return str(name)", 1)
    commit_file(path, "src/store.py", fixed, LONG_TITLE, body="The export broke in 2.1.\n\nRefs #7")
    commit_file(path, "notes.txt", "hello\n", "feat: add notes")
    assert CliRunner().invoke(app, ["scan", str(path)]).exit_code == 0
    return path


@pytest.fixture
def repo(scanned_repo: Path, tmp_path: Path) -> Path:
    """A scanned repository with one fix, in `Store.load`."""
    return Path(shutil.copytree(scanned_repo, tmp_path / "repo"))


def explain(repo: Path, *args: str, env: dict[str, str] | None = None) -> Result:
    return CliRunner().invoke(app, ["explain", *args, "--repo", str(repo)], env=env)


def test_piped_output_keeps_each_scar_on_one_line(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("COLUMNS", raising=False)

    lines = explain(repo, "src/store.py").output.splitlines()

    assert any(line.endswith(LONG_TITLE) for line in lines)
    assert not any(line != line.rstrip() for line in lines)


def test_a_terminal_wraps_long_titles(repo: Path) -> None:
    output = explain(repo, "src/store.py", env={"COLUMNS": "80"}).output

    assert max(map(len, output.splitlines())) <= 80
    assert " ".join(output.split()).count(LONG_TITLE) == 1


@pytest.mark.parametrize("no_color", [True, False])
def test_colors_can_be_turned_off(
    repo: Path, monkeypatch: pytest.MonkeyPatch, no_color: bool
) -> None:
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    else:
        monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(cli, "console", Console(force_terminal=True, legacy_windows=False))

    output = explain(repo, "src/store.py").output

    # 32 is green, for the low risk. Bold and dim aren't colors.
    assert ("32m" in output) is not no_color


def test_an_up_to_date_index_is_not_mentioned(repo: Path) -> None:
    assert explain(repo, "src/store.py").stderr == ""


def test_explain_says_how_far_the_index_is_behind(repo: Path) -> None:
    commit_file(repo, "notes.txt", "1\n", "feat: more notes")
    assert "it's 1 commit behind" in explain(repo, "src/store.py").stderr

    git(repo, "checkout", "-q", "-b", "side", "HEAD~1")
    commit_file(repo, "side.txt", "1\n", "feat: side")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")

    # The merge and both commits it doesn't know.
    result = explain(repo, "src/store.py")
    assert "it's 3 commits behind" in result.stderr
    assert "scarfile scan" in result.stderr
    assert result.exit_code == 0


def test_explain_says_when_the_index_is_about_another_history(repo: Path) -> None:
    git(repo, "checkout", "-q", "--orphan", "fresh")
    git(repo, "commit", "-q", "-m", "Start over")

    assert "none of the latest commits are in it" in explain(repo, "src/store.py").stderr


def test_rules_are_shown_without_an_index_but_it_says_so(repo: Path) -> None:
    CliRunner().invoke(app, ["pin", "src/store.py", "Keep names", "--repo", str(repo)])
    (repo / ".scarfile" / "scarfile.db").unlink()

    result = explain(repo, "src/store.py")

    assert result.exit_code == 0
    assert "Keep names" in result.stdout
    assert "Only pinned rules are shown" in result.stderr
    assert "scanned" not in result.stdout


@pytest.mark.parametrize("target", ["store.py", "src/stroe.py", "SRC/Store.py", "lib/store.py"])
def test_a_wrong_path_gets_a_suggestion(repo: Path, target: str) -> None:
    result = explain(repo, target)

    # macOS and Windows find the file whatever the case.
    if (repo / target).exists():
        pytest.skip("the file system ignores case")
    assert result.exit_code == 1
    assert f"no file called {target}. Did you mean src/store.py?" in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("symbol", ["Store.laod", "store.load", "Shop.load", "laod"])
def test_a_wrong_symbol_gets_a_suggestion(repo: Path, symbol: str) -> None:
    result = explain(repo, f"src/store.py::{symbol}")

    assert result.exit_code == 1
    assert f"called {symbol}. Did you mean Store.load" in result.stderr


def test_a_wrong_symbol_is_noticed_even_if_a_rule_covers_the_file(repo: Path) -> None:
    CliRunner().invoke(app, ["pin", "src/store.py", "Keep names", "--repo", str(repo)])

    assert explain(repo, "src/store.py::Store.laod").exit_code == 1
    assert explain(repo, "src/store.py::helper").exit_code == 0


def test_a_rule_makes_a_target_known(repo: Path) -> None:
    CliRunner().invoke(app, ["pin", "later.py::Plan", "Keep it small", "--repo", str(repo)])

    assert "Keep it small" in explain(repo, "later.py").stdout
    assert "Keep it small" in explain(repo, "later.py::Plan").stdout


def test_nothing_similar_means_no_suggestion(repo: Path) -> None:
    result = explain(repo, "zzz.rs")

    assert result.exit_code == 1
    assert "Did you mean" not in result.stderr


@pytest.mark.parametrize("target", ["notes.txt", "notes.txt::load", "src/store.py::helper", "new.py"])
def test_a_target_that_exists_without_scars_is_fine(repo: Path, target: str) -> None:
    (repo / "new.py").write_text("x = 1\n", encoding="utf-8")

    result = explain(repo, target)

    assert result.exit_code == 0
    assert "No scars recorded for" in result.stdout


def test_a_deleted_file_is_still_known(repo: Path) -> None:
    git(repo, "rm", "-q", "notes.txt")

    assert "No scars recorded for" in explain(repo, "notes.txt").stdout


def test_a_directory_points_to_top(repo: Path) -> None:
    result = explain(repo, "src")

    assert result.exit_code == 1
    assert "scarfile top --path src" in result.stderr


def test_a_filter_without_matches_says_so(repo: Path) -> None:
    assert "No matching scars" in explain(repo, "src/store.py", "--signal", "revert").stdout


def test_a_full_symbol_id_works_as_the_second_argument(repo: Path) -> None:
    assert "Store.load" in explain(repo, "src/store.py", "src/store.py::Store.load").stdout


def fix_hash(repo: Path) -> str:
    return git(repo, "log", "--format=%H", "--grep=keep the spaces")


@pytest.mark.parametrize("length", [7, 12, 40])
def test_a_commit_shows_its_message_and_where_it_left_scars(repo: Path, length: int) -> None:
    result = explain(repo, fix_hash(repo)[:length].upper())

    assert result.exit_code == 0, result.output
    assert LONG_TITLE in result.stdout
    assert "by Test Author, bugfix" in result.stdout
    assert "The export broke in 2.1." in result.stdout
    assert "src/store.py::Store.load" in result.stdout


def test_a_commit_without_scars_says_so(repo: Path) -> None:
    output = explain(repo, git(repo, "rev-parse", "HEAD")).stdout

    assert "feat: add notes" in output
    assert "left no scars" in output


def test_an_unknown_commit_is_an_error(repo: Path) -> None:
    result = explain(repo, "0123abc")

    assert result.exit_code == 1
    assert "no file or scanned commit called 0123abc" in result.stderr


def test_a_hash_that_fits_two_commits_is_an_error(repo: Path) -> None:
    with ScarStore(repo / DEFAULT_DB_RELATIVE_PATH) as store:
        for last in "12":
            store.upsert_commit(CommitRecord("abcdef0" + last * 33, "A", "a@b.c", "2026-01-01", "x"))

    assert "fits 2 commits" in explain(repo, "abcdef0").stderr
    assert explain(repo, "abcdef01").exit_code == 0


def test_a_file_named_like_a_hash_is_still_a_file(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = fix_hash(repo)[:7]
    (repo / name).write_text("x", encoding="utf-8")
    monkeypatch.chdir(repo)

    assert "No scars recorded for" in explain(repo, name).stdout


def test_diff_leaves_out_the_hunks_of_other_symbols(repo: Path) -> None:
    # Git joins changes that are close together into one hunk, so keep these apart.
    source = SOURCE.replace("def helper", "# Helpers\n" * 10 + "\n\ndef helper")
    commit_file(repo, "src/store.py", source, "docs: add a comment")
    changed = source.replace("return name", "return name.strip()").replace("return 1", "return 2")
    commit_file(repo, "src/store.py", changed, "fix: strip names")
    CliRunner().invoke(app, ["scan", str(repo)])

    save = explain(repo, "src/store.py::Store.save", "--diff").stdout
    helper = explain(repo, "src/store.py", "helper", "--diff").stdout
    whole_commit = explain(repo, git(repo, "rev-parse", "HEAD"), "--diff").stdout

    assert "    -        return name\n    +        return name.strip()\n" in save
    assert "return 2" not in save
    assert "    -    return 1\n    +    return 2\n" in helper
    assert "strip()" not in helper
    assert "strip()" in whole_commit
    assert "return 2" in whole_commit


def test_diff_follows_a_renamed_file(repo: Path) -> None:
    git(repo, "mv", "src/store.py", "src/shop.py")
    git(repo, "commit", "-q", "-m", "refactor: rename store")
    CliRunner().invoke(app, ["scan", str(repo)])

    assert "return str(name)" in explain(repo, "src/store.py::Store.load", "--diff").stdout


def test_diff_of_a_file_without_symbols(repo: Path) -> None:
    commit_file(repo, "notes.cfg", "a = [b]\n", "fix: missing setting")
    CliRunner().invoke(app, ["scan", str(repo)])

    assert "    +a = [b]" in explain(repo, "notes.cfg", "--diff").stdout


def test_a_long_diff_is_cut(repo: Path) -> None:
    commit_file(repo, "big.cfg", "line\n" * 100, "fix: missing settings")
    CliRunner().invoke(app, ["scan", str(repo)])

    output = explain(repo, "big.cfg", "--diff").stdout

    assert output.count("+line") == 39
    assert "61 more lines, see git show" in output


def test_a_commit_mentions_the_diff_option(repo: Path) -> None:
    assert "Add --diff to see what changed." in explain(repo, fix_hash(repo)).stdout
    assert "Add --diff" not in explain(repo, fix_hash(repo), "--diff").stdout


def explain_json(repo: Path, *args: str) -> dict:
    result = explain(repo, *args, "--format", "json")
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_json_for_a_file(repo: Path) -> None:
    CliRunner().invoke(app, ["pin", "src/store.py::Store", "Keep names", "--repo", str(repo)])

    answer = explain_json(repo, "src/store.py", "Store.load", "--diff")

    assert answer["file_path"] == "src/store.py"
    assert answer["symbol"] == "Store.load"
    assert (answer["scanned"], answer["risk"], answer["break_count"]) == (True, "low", 1)
    assert [rule["rule"] for rule in answer["pinned_rules"]] == ["Keep names"]
    (place,) = answer["places"]
    assert place["symbol_id"] == "src/store.py::Store.load"
    (found,) = place["scars"]
    assert found["commit_hash"] == fix_hash(repo)
    assert found["subject"] == LONG_TITLE
    assert found["signal_type"] == "bugfix"
    assert "+        return str(name)" in found["diff"]


def test_json_for_a_commit(repo: Path) -> None:
    answer = explain_json(repo, fix_hash(repo)[:8])

    assert answer["body"].startswith("The export broke in 2.1.")
    assert [scar["symbol_id"] for scar in answer["scars"]] == ["src/store.py::Store.load"]
    assert "diff" not in answer["scars"][0]


def test_json_without_scars_is_still_json(repo: Path) -> None:
    answer = explain_json(repo, "notes.txt")

    assert (answer["risk"], answer["break_count"], answer["places"]) == (None, 0, [])


def test_json_has_everything_unless_limited(repo: Path) -> None:
    for number in range(12):
        commit_file(repo, "a.cfg", f"{number}\n", f"fix: case {number}")
    CliRunner().invoke(app, ["scan", str(repo)])

    (everything,) = explain_json(repo, "a.cfg")["places"]
    (limited,) = explain_json(repo, "a.cfg", "--limit", "3")["places"]

    assert (len(everything["scars"]), everything["hidden_scars"]) == (12, 0)
    assert (len(limited["scars"]), limited["hidden_scars"]) == (3, 9)


def test_json_is_never_mixed_with_notices(repo: Path) -> None:
    git(repo, "mv", "src/store.py", "src/shop.py")
    git(repo, "commit", "-q", "-m", "refactor: rename store")
    CliRunner().invoke(app, ["scan", str(repo)])
    commit_file(repo, "notes.txt", "1\n", "feat: more notes")

    result = explain(repo, "src/store.py", "--format", "json")

    assert json.loads(result.stdout)["file_path"] == "src/shop.py"
    assert "is now src/shop.py" in result.stderr
    assert "1 commit behind" in result.stderr
