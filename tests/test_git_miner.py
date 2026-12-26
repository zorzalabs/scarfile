"""Integration tests for scarfile git miner, SQLite/FTS5 store, and CLI."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.cli import _resolve_diff_symbols, app
from scarfile.git_miner import GitMinerError, mine_repository
from scarfile.store import (
    DEFAULT_DB_RELATIVE_PATH,
    CommitRecord,
    InvariantRecord,
    ScarStore,
)


def test_mine_normal_bugfix_and_revert_commits(tmp_path: Path) -> None:
    """Verify scan accuracy across normal commits, a bugfix commit, and a revert commit."""
    repo = init_repo(tmp_path / "sample_repo")

    normal_init = commit_file(
        repo,
        "src/auth.py",
        "def verify(token: str) -> bool:\n    return bool(token)\n",
        "feat: initialize auth verification module",
    )
    normal_docs = commit_file(
        repo,
        "README.md",
        "# Sample\nUses UTF-8 encoding with a prefix fixture.\n",
        "docs: document UTF-8 prefix fixture conventions",
    )
    bugfix_hash = commit_file(
        repo,
        "src/auth.py",
        "def verify(token: str) -> bool:\n    return bool(token and token.strip())\n",
        "fix: reject whitespace-only tokens (#42)",
    )
    commit_file(
        repo,
        "src/auth.py",
        "CACHE = {}\ndef verify(token: str) -> bool:\n    return token in CACHE\n",
        "feat: add aggressive in-memory token cache",
    )
    git(repo, "revert", "--no-edit", "HEAD")
    revert_hash = git(repo, "rev-parse", "HEAD")

    result = mine_repository(repo)

    assert result.repo_root == repo.resolve()
    assert len(result.commits) == 5

    by_hash = {c.commit_hash: c for c in result.commits}
    assert by_hash[normal_init].matched_signals == ()
    assert by_hash[normal_docs].matched_signals == ()

    # Only the bugfix and revert commits should generate invariants.
    assert len(result.invariants) == 2

    inv_by_signal = {inv.signal_type: inv for inv in result.invariants}
    assert set(inv_by_signal) == {"bugfix", "revert"}

    bugfix_inv = inv_by_signal["bugfix"]
    assert bugfix_inv.commit_hash == bugfix_hash
    assert bugfix_inv.file_path == "src/auth.py"
    assert bugfix_inv.confidence >= 0.80
    assert "#42" in bugfix_inv.summary

    revert_inv = inv_by_signal["revert"]
    assert revert_inv.commit_hash == revert_hash
    assert revert_inv.file_path == "src/auth.py"
    assert revert_inv.confidence >= 0.90
    assert "Revert" in revert_inv.summary


def test_revert_of_bugfix_classified_as_revert(tmp_path: Path) -> None:
    """Reverting a commit whose subject contains 'fix:' must classify as 'revert'."""
    repo = init_repo(tmp_path / "revert_fix_repo")
    commit_file(repo, "app.py", "x = 1\n", "feat: initial app")
    bugfix_hash = commit_file(repo, "app.py", "x = 2\n", "fix: retry failed writes")
    git(repo, "revert", "--no-edit", "HEAD")
    revert_hash = git(repo, "rev-parse", "HEAD")

    result = mine_repository(repo)
    inv_by_commit = {inv.commit_hash: inv for inv in result.invariants}

    assert inv_by_commit[bugfix_hash].signal_type == "bugfix"
    assert inv_by_commit[revert_hash].signal_type == "revert"


def test_high_signal_keywords(tmp_path: Path) -> None:
    """Detect hotfix, race_condition, workaround and regression commits."""
    repo = init_repo(tmp_path / "signals_repo")
    commit_file(repo, "service.py", "v = 0\n", "chore: scaffold service")

    hotfix_hash = commit_file(
        repo,
        "service.py",
        "v = 1\n",
        "hotfix: mitigate checkout outage",
    )
    race_hash = commit_file(
        repo,
        "worker.py",
        "lock = True\n",
        "Resolve race condition in background worker",
    )
    workaround_hash = commit_file(
        repo,
        "parser.py",
        "compat = True\n",
        "Add workaround for upstream parser quirk",
    )
    regression_hash = commit_file(
        repo,
        "billing.py",
        "tax = 0.2\n",
        "Prevent billing regression introduced in v2",
    )
    result = mine_repository(repo, hotspot_threshold=5)
    by_commit = {inv.commit_hash: inv for inv in result.invariants}

    assert by_commit[hotfix_hash].signal_type == "hotfix"
    assert by_commit[race_hash].signal_type == "race_condition"
    assert by_commit[workaround_hash].signal_type == "workaround"
    assert by_commit[regression_hash].signal_type == "regression"


def test_repeated_fix_hotspot_detection(tmp_path: Path) -> None:
    """Emit a hotspot invariant when a file accumulates repeated fix commits."""
    repo = init_repo(tmp_path / "hotspot_repo")
    commit_file(repo, "src/billing.py", "a = 0\n", "feat: add billing module")
    commit_file(repo, "src/utils.py", "u = 0\n", "feat: add utils module")

    commit_file(repo, "src/billing.py", "a = 1\n", "fix: rounding error on discounts")
    commit_file(repo, "src/billing.py", "a = 2\n", "hotfix: handle zero-dollar invoices")
    latest_fix = commit_file(
        repo,
        "src/billing.py",
        "a = 3\n",
        "fix: workaround for negative tax edge case",
    )
    commit_file(repo, "src/utils.py", "u = 1\n", "fix: trim trailing slash")

    result = mine_repository(repo, hotspot_threshold=3)
    hotspots = [inv for inv in result.invariants if inv.signal_type == "hotspot"]

    assert len(hotspots) == 1
    assert hotspots[0].file_path == "src/billing.py"
    assert hotspots[0].commit_hash == latest_fix
    assert "3 fix/regression commits" in hotspots[0].summary


def test_empty_repo_handled_safely(tmp_path: Path) -> None:
    """Empty git repositories with zero commits must not crash."""
    repo = init_repo(tmp_path / "empty_repo")

    result = mine_repository(repo)

    assert result.repo_root == repo.resolve()
    assert result.commits == []
    assert result.invariants == []


def test_non_git_directory_raises_error(tmp_path: Path) -> None:
    """Mining a plain non-git directory raises GitMinerError."""
    plain_dir = tmp_path / "not_a_repo"
    plain_dir.mkdir()

    with pytest.raises(GitMinerError):
        mine_repository(plain_dir)


def test_renamed_file_history_tracked_to_canonical_path(tmp_path: Path) -> None:
    """Earlier fixes on a renamed file resolve cleanly to the file's current path."""
    repo = init_repo(tmp_path / "rename_repo")
    commit_file(
        repo,
        "src/old_parser.py",
        "def parse(x):\n    return x\n",
        "feat: add parser",
    )
    bugfix_hash = commit_file(
        repo,
        "src/old_parser.py",
        "def parse(x):\n    return x or ''\n",
        "fix: guard against None input in parser",
    )

    git(repo, "mv", "src/old_parser.py", "src/new_parser.py")
    git(repo, "commit", "-m", "refactor: rename parser module")

    result = mine_repository(repo)
    bugfix_invariants = [inv for inv in result.invariants if inv.commit_hash == bugfix_hash]

    assert len(bugfix_invariants) == 1
    assert bugfix_invariants[0].file_path == "src/new_parser.py"
    assert bugfix_invariants[0].signal_type == "bugfix"


def test_merge_commit_handled_safely(tmp_path: Path) -> None:
    """Merge commits with multiple parents are mined cleanly without crashing."""
    repo = init_repo(tmp_path / "merge_repo")
    commit_file(repo, "core.py", "core = 1\n", "feat: initial core")

    git(repo, "checkout", "-b", "fix-branch")
    branch_fix = commit_file(
        repo,
        "core.py",
        "core = 2\n",
        "fix: prevent crash on empty payload",
    )

    git(repo, "checkout", "main")
    commit_file(repo, "notes.txt", "hello\n", "docs: add notes")
    git(repo, "merge", "--no-ff", "fix-branch", "-m", "Merge branch 'fix-branch'")
    merge_hash = git(repo, "rev-parse", "HEAD")

    result = mine_repository(repo)
    commits_by_hash = {c.commit_hash: c for c in result.commits}

    assert commits_by_hash[merge_hash].is_merge is True
    assert any(
        inv.commit_hash == branch_fix and inv.signal_type == "bugfix"
        for inv in result.invariants
    )


def test_store_schema_idempotency_and_fts5_search(tmp_path: Path) -> None:
    """Verify SQLite tables, required columns, upsert idempotency, and FTS5 search."""
    db_path = tmp_path / "scarfile.db"

    with ScarStore(db_path) as store:
        commit = CommitRecord(
            commit_hash="abc123def456",
            author_name="Ada",
            author_email="ada@example.com",
            authored_at="2026-01-10T12:00:00+00:00",
            subject="fix: avoid race condition in session store (#99)",
            files_changed=("src/session.py",),
        )
        invariant = InvariantRecord(
            symbol_id="",
            file_path="src/session.py",
            commit_hash="abc123def456",
            signal_type="race_condition",
            confidence=0.94,
            summary="fix: avoid race condition in session store (#99)",
            created_at="2026-01-10T12:00:00+00:00",
        )

        store.upsert_commit(commit)
        store.upsert_invariant(invariant)
        # Re-upserting must be idempotent (no duplicate rows).
        store.upsert_commit(commit)
        store.upsert_invariant(invariant)

        stats = store.get_stats()
        assert stats.commit_count == 1
        assert stats.invariant_count == 1

        fts_hits = store.search_invariants("race session")
        assert len(fts_hits) == 1
        assert fts_hits[0].invariant.file_path == "src/session.py"

        ref_hits = store.search_invariants("#99")
        assert len(ref_hits) == 1

    # Inspect schema directly via sqlite3.
    conn = sqlite3.connect(db_path)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        assert {"commits", "invariants", "invariants_fts"}.issubset(tables)

        inv_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(invariants)").fetchall()
        }
        assert {
            "symbol_id",
            "file_path",
            "commit_hash",
            "signal_type",
            "confidence",
            "summary",
            "created_at",
        }.issubset(inv_columns)
    finally:
        conn.close()


def test_cli_scan_and_explain_end_to_end(tmp_path: Path) -> None:
    """Exercise `scarfile scan` and `scarfile explain` end-to-end against a temp repo."""
    repo = init_repo(tmp_path / "cli_repo")
    commit_file(repo, "src/app.py", "def run():\n    return 1\n", "feat: add app")
    commit_file(repo, "README.md", "docs\n", "docs: add readme")
    commit_file(
        repo,
        "src/app.py",
        "def run():\n    return 2\n",
        "fix: handle empty config gracefully (#17)",
    )
    commit_file(repo, "src/app.py", "def run():\n    return 3\n", "feat: experimental mode")
    git(repo, "revert", "--no-edit", "HEAD")

    runner = CliRunner()

    # Explaining before scanning should fail with a helpful message.
    pre_explain = runner.invoke(app, ["explain", "src/app.py", "--repo", str(repo)])
    assert pre_explain.exit_code == 1

    scan_result = runner.invoke(app, ["scan", str(repo)])
    assert scan_result.exit_code == 0, scan_result.output
    assert (repo / DEFAULT_DB_RELATIVE_PATH).exists()
    assert "bugfix" in scan_result.output
    assert "revert" in scan_result.output

    explain_app = runner.invoke(app, ["explain", "src/app.py", "--repo", str(repo)])
    assert explain_app.exit_code == 0, explain_app.output
    assert "bugfix" in explain_app.output
    assert "revert" in explain_app.output
    assert "#17" in explain_app.output

    explain_clean = runner.invoke(app, ["explain", "README.md", "--repo", str(repo)])
    assert explain_clean.exit_code == 0, explain_clean.output
    assert "No scars recorded" in explain_clean.output

    # Empty repo scan should succeed cleanly.
    empty_repo = init_repo(tmp_path / "cli_empty")
    empty_scan = runner.invoke(app, ["scan", str(empty_repo)])
    assert empty_scan.exit_code == 0, empty_scan.output
    assert "no commits yet" in empty_scan.output.lower()


def test_repeated_fixes_of_one_function_make_it_a_hotspot(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "symbol_hotspot")
    source = "def load():\n    return {}\n\n\ndef save():\n    return {}\n"
    commit_file(repo, "app.py", source.format(0, 0), "feat: add app")
    commit_file(repo, "app.py", source.format(1, 0), "fix: load the right row")
    for number in (1, 2, 3):
        commit_file(repo, "app.py", source.format(1, number), f"fix: save attempt {number}")

    result = mine_repository(repo, hotspot_threshold=3, symbol_resolver=_resolve_diff_symbols)

    hotspots = {inv.symbol_id: inv for inv in result.invariants if inv.signal_type == "hotspot"}
    assert set(hotspots) == {"", "app.py::save"}
    assert hotspots["app.py::save"].summary == (
        "Repeated-fix hotspot: 3 fix/regression commits touched app.py::save "
        "(latest: fix: save attempt 3)"
    )
    assert "4 fix/regression commits touched app.py " in hotspots[""].summary


def _merge_branch(repo: Path, files: dict[str, str], message: str, merge_message: str) -> None:
    git(repo, "checkout", "-q", "-b", "topic")
    for path, content in files.items():
        commit_file(repo, path, content, message)
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", merge_message, "topic")
    git(repo, "branch", "-q", "-D", "topic")


def test_a_merged_fix_counts_once(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "merged")
    commit_file(repo, "app.py", "x = 0\n", "feat: add app")
    for number in (1, 2):
        _merge_branch(
            repo, {"app.py": f"x = {number}\n"}, f"fix: attempt {number}", f"fix: attempt (#{number})"
        )

    result = mine_repository(repo, hotspot_threshold=3)

    # Two fixes, not four, so this isn't a hotspot either.
    assert [inv.summary for inv in result.invariants] == ["fix: attempt 2", "fix: attempt 1"]


def test_a_merge_keeps_its_scar_when_its_commits_have_none(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "titled_merge")
    commit_file(repo, "app.py", "x = 0\n", "feat: add app")
    _merge_branch(repo, {"app.py": "x = 1\n"}, "review comments", "fix: wrong start value (#7)")

    result = mine_repository(repo)

    assert [inv.summary for inv in result.invariants] == ["fix: wrong start value (#7)"]


def test_a_fix_on_the_main_line_does_not_hide_a_merged_one(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "both")
    commit_file(repo, "app.py", "x = 0\n", "feat: add app")
    commit_file(repo, "app.py", "x = 1\n", "fix: first")
    _merge_branch(repo, {"app.py": "x = 2\n"}, "more work", "fix: second (#8)")

    assert len(mine_repository(repo).invariants) == 2
