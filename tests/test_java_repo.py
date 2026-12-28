"""End-to-end tests on a repository of Java code, mostly about overloads."""

from __future__ import annotations

import json
from pathlib import Path

from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.checker import check_repository
from scarfile.cli import app
from scarfile.mcp_server import check_diff_risk
from scarfile.store import DEFAULT_DB_RELATIVE_PATH, ScarStore

PATH = "src/main/java/app/Gson.java"
ONE_METHOD = """\
package app;

class Gson {
    String toJson(Object src) {
        return src.toString();
    }
}
"""
ONE_METHOD_FIXED = ONE_METHOD.replace(
    "        return src.toString();\n",
    '        if (src == null) {\n            return "null";\n        }\n        return src.toString();\n',
)
OVERLOADED = ONE_METHOD_FIXED[:-2] + """\

    String toJson(Object src, Type type) {
        return write(src, type);
    }
}
"""
OVERLOADED_FIXED = OVERLOADED.replace("write(src, type)", "write(src, box(type))")


def _java_repo(path: Path) -> tuple[Path, str, str]:
    """Return a scanned repo, the fix from before the overload, and the fix to the new overload."""
    repo = init_repo(path)
    commit_file(repo, PATH, ONE_METHOD, "feat: add Gson")
    first = commit_file(repo, PATH, ONE_METHOD_FIXED, "fix: crash when src is null")
    commit_file(repo, PATH, OVERLOADED, "feat: accept a type")
    second = commit_file(repo, PATH, OVERLOADED_FIXED, "fix: wrong output for primitive types")
    result = CliRunner().invoke(app, ["scan", str(repo)])
    assert result.exit_code == 0, result.output
    return repo, first, second


def _stage(repo: Path, content: str) -> None:
    (repo / PATH).write_text(content, encoding="utf-8")
    git(repo, "add", PATH)


def test_scan_anchors_java_fixes_to_the_overload(tmp_path: Path) -> None:
    repo, first, second = _java_repo(tmp_path / "java_repo")

    with ScarStore(repo / DEFAULT_DB_RELATIVE_PATH) as store:
        scars = store.get_invariants_for_file(PATH)

    assert {
        s.invariant.commit_hash: s.invariant.symbol_id
        for s in scars
        if s.invariant.signal_type == "bugfix"
    } == {
        first: f"{PATH}::Gson.toJson",
        second: f"{PATH}::Gson.toJson(Object,Type)",
    }


def test_check_keeps_scars_from_before_the_overload_and_skips_the_other_one(tmp_path: Path) -> None:
    repo, first, second = _java_repo(tmp_path / "java_repo")

    _stage(repo, OVERLOADED_FIXED.replace("src == null", "null == src"))
    result = check_repository(repo, staged=True)
    assert result.targets[0].touched_symbols == (f"{PATH}::Gson.toJson(Object)",)
    assert {w.commit_hash for w in result.warnings if w.signal_type == "bugfix"} == {first}

    _stage(repo, OVERLOADED_FIXED.replace("box(type)", "wrap(type)"))
    warnings = check_repository(repo, staged=True).warnings
    assert {w.commit_hash for w in warnings if w.signal_type == "bugfix"} == {first, second}

    risk = check_diff_risk(git(repo, "diff", "--cached"), repo_path=str(repo))
    assert {w["commit_hash"] for w in risk["warnings"] if w["signal_type"] == "bugfix"} == {
        first,
        second,
    }


def test_rule_pinned_to_a_plain_name_covers_every_overload(tmp_path: Path) -> None:
    repo, _, _ = _java_repo(tmp_path / "java_repo")
    for symbol, rule in (("Gson.toJson", "for all"), ("Gson.toJson(Object, Type)", "for one")):
        pinned = CliRunner().invoke(app, ["pin", f"{PATH}::{symbol}", rule, "--repo", str(repo)])
        assert pinned.exit_code == 0, pinned.output

    def rules_for(content: str) -> list[str]:
        _stage(repo, content)
        warnings = check_repository(repo, staged=True).warnings
        return sorted(w.message for w in warnings if w.kind == "pinned_rule")

    assert rules_for(OVERLOADED_FIXED.replace("src == null", "null == src")) == ["for all"]
    assert rules_for(OVERLOADED_FIXED.replace("box(type)", "wrap(type)")) == ["for all", "for one"]


def test_explain_takes_the_plain_name_or_one_overload(tmp_path: Path) -> None:
    repo, first, second = _java_repo(tmp_path / "java_repo")

    def commits(symbol: str) -> set[str]:
        result = CliRunner().invoke(
            app, ["explain", f"{PATH}::{symbol}", "--repo", str(repo), "--format", "json"]
        )
        assert result.exit_code == 0, result.output
        places = json.loads(result.output)["places"]
        return {scar["commit_hash"] for place in places for scar in place["scars"]}

    assert commits("Gson.toJson") == {first, second}
    assert commits("Gson.toJson(Object, Type)") == {first, second}
    assert commits("Gson.toJson(Object)") == {first}
