"""Integration tests for scarfile diff checker, line-shift resilience, pin, and explain."""

from __future__ import annotations

import json
from pathlib import Path

from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.checker import check_repository
from scarfile.cli import app
from scarfile.store import DEFAULT_RULES_RELATIVE_PATH


def test_line_shift_resilience_python_and_typescript(tmp_path: Path) -> None:
    """Moving a function down 20+ lines still matches its AST-anchored invariant."""
    repo = init_repo(tmp_path / "line_shift_repo")

    commit_file(
        repo,
        "src/auth.py",
        (
            "def verify_token(token: str) -> bool:\n"
            "    return bool(token)\n"
        ),
        "feat: add verify_token",
    )
    commit_file(
        repo,
        "src/auth.py",
        (
            "def verify_token(token: str) -> bool:\n"
            "    return bool(token and token.strip())\n"
        ),
        "fix: reject blank bearer tokens (#42)",
    )

    commit_file(
        repo,
        "src/pricing.ts",
        (
            "export class Pricer {\n"
            "  compute(cents: number): number {\n"
            "    return cents;\n"
            "  }\n"
            "}\n"
        ),
        "feat: add Pricer",
    )
    commit_file(
        repo,
        "src/pricing.ts",
        (
            "export class Pricer {\n"
            "  compute(cents: number): number {\n"
            "    return Math.max(0, cents);\n"
            "  }\n"
            "}\n"
        ),
        "fix: prevent negative pricing regression (#77)",
    )

    runner = CliRunner()
    scan_res = runner.invoke(app, ["scan", str(repo)])
    assert scan_res.exit_code == 0, scan_res.output

    # Shift both functions down by 20+ lines via new helper code (WITHOUT re-scanning).
    py_padding = "".join(f"def helper_{i}() -> int:\n    return {i}\n\n" for i in range(8))
    assert len(py_padding.splitlines()) >= 20

    shifted_py = (
        py_padding
        + "def verify_token(token: str) -> bool:\n"
        + "    return bool(token and token.strip())\n"
    )
    commit_file(repo, "src/auth.py", shifted_py, "refactor: add helper functions above verify")

    ts_padding = "".join(f"export function pad{i}(): number {{ return {i}; }}\n" for i in range(22))
    shifted_ts = (
        ts_padding
        + "export class Pricer {\n"
        + "  compute(cents: number): number {\n"
        + "    return Math.max(0, cents);\n"
        + "  }\n"
        + "}\n"
    )
    commit_file(repo, "src/pricing.ts", shifted_ts, "refactor: add TS helpers above Pricer")

    # 1. Editing an UNRELATED helper function must NOT trigger verify_token's scar.
    unrelated_edit = shifted_py.replace("return 0", "return 999")
    (repo / "src/auth.py").write_text(unrelated_edit, encoding="utf-8")
    clean_check = check_repository(repo, staged=False)
    assert not clean_check.has_warnings

    # 2. Editing verify_token (now shifted down 24+ lines) and Pricer.compute (shifted 22+ lines)
    #    MUST still match their AST-anchored invariants!
    modified_py = shifted_py.replace(
        "return bool(token and token.strip())",
        "return len(token) > 0",
    )
    (repo / "src/auth.py").write_text(modified_py, encoding="utf-8")

    modified_ts = shifted_ts.replace(
        "return Math.max(0, cents);",
        "return cents;",
    )
    (repo / "src/pricing.ts").write_text(modified_ts, encoding="utf-8")

    check_res = check_repository(repo, staged=False)
    assert check_res.has_warnings
    matched_symbols = {w.symbol_id for w in check_res.warnings}
    assert matched_symbols == {
        "src/auth.py::verify_token",
        "src/pricing.ts::Pricer.compute",
    }
    assert any("#42" in w.message for w in check_res.warnings)
    assert any("#77" in w.message for w in check_res.warnings)


def test_pin_and_explain_symbol_filtering(tmp_path: Path) -> None:
    """`scarfile pin` writes `.scarfile/rules.json` and `explain` shows both scars and rules."""
    repo = init_repo(tmp_path / "pin_explain_repo")

    commit_file(
        repo,
        "src/auth.py",
        (
            "class AuthService:\n"
            "    def verify(self, token: str) -> bool:\n"
            "        return bool(token)\n\n"
            "    def logout(self, user_id: str) -> None:\n"
            "        pass\n"
        ),
        "feat: add AuthService",
    )
    commit_file(
        repo,
        "src/auth.py",
        (
            "class AuthService:\n"
            "    def verify(self, token: str) -> bool:\n"
            "        return bool(token and token.strip())\n\n"
            "    def logout(self, user_id: str) -> None:\n"
            "        pass\n"
        ),
        "fix: reject whitespace tokens in verify (#15)",
    )
    commit_file(
        repo,
        "src/auth.py",
        (
            "class AuthService:\n"
            "    def verify(self, token: str) -> bool:\n"
            "        return bool(token and token.strip())\n\n"
            "    def logout(self, user_id: str) -> None:\n"
            "        if not user_id:\n"
            "            return\n"
        ),
        "fix: guard empty user_id in logout (#16)",
    )

    runner = CliRunner()
    assert runner.invoke(app, ["scan", str(repo)]).exit_code == 0

    # Pin a symbol-level rule and a file-level rule.
    pin_sym = runner.invoke(
        app,
        [
            "pin",
            "src/auth.py::AuthService.verify",
            "Always reject expired and whitespace-only tokens",
            "--repo",
            str(repo),
        ],
    )
    assert pin_sym.exit_code == 0, pin_sym.output

    pin_file = runner.invoke(
        app,
        [
            "pin",
            "src/auth.py",
            "Run auth integration suite before merging",
            "--repo",
            str(repo),
        ],
    )
    assert pin_file.exit_code == 0, pin_file.output

    # Pinning the exact same rule again deduplicates cleanly.
    pin_dup = runner.invoke(
        app,
        [
            "pin",
            "src/auth.py::AuthService.verify",
            "Always reject expired and whitespace-only tokens",
            "--repo",
            str(repo),
        ],
    )
    assert pin_dup.exit_code == 0

    rules_file = repo / DEFAULT_RULES_RELATIVE_PATH
    assert rules_file.exists()
    raw_rules = json.loads(rules_file.read_text(encoding="utf-8"))
    assert isinstance(raw_rules, list)
    assert len(raw_rules) == 2
    for entry in raw_rules:
        assert set(entry.keys()) == {"id", "symbol_id", "file_path", "rule", "created_at"}
        assert entry["id"]
        assert entry["created_at"]

    assert raw_rules[0]["symbol_id"] == "src/auth.py::AuthService.verify"
    assert raw_rules[0]["file_path"] == "src/auth.py"
    assert raw_rules[1]["symbol_id"] == ""
    assert raw_rules[1]["file_path"] == "src/auth.py"

    # File-level explain shows both mined scars and both pinned rules.
    explain_all = runner.invoke(
        app,
        ["explain", "src/auth.py", "--repo", str(repo)],
        env={"COLUMNS": "160"},
    )
    assert explain_all.exit_code == 0, explain_all.output
    assert "#15" in explain_all.output
    assert "#16" in explain_all.output
    assert "expired and whitespace-only" in explain_all.output
    assert "auth integration suite" in explain_all.output

    # Symbol-filtered explain leaves out logout's scar, but not the rule for the whole file.
    explain_verify = runner.invoke(
        app,
        ["explain", "src/auth.py", "AuthService.verify", "--repo", str(repo)],
        env={"COLUMNS": "160"},
    )
    assert explain_verify.exit_code == 0, explain_verify.output
    assert "#15" in explain_verify.output
    assert "expired and whitespace-only" in explain_verify.output
    assert "#16" not in explain_verify.output
    assert "auth integration suite" in explain_verify.output


def test_check_staged_and_strict_exit_codes(tmp_path: Path) -> None:
    """Verify `scarfile check --staged` and `--strict` exit codes and staged blob accuracy."""
    repo = init_repo(tmp_path / "check_staged_repo")

    initial_code = (
        "class PaymentService:\n"
        "    def charge(self, amount: int) -> int:\n"
        "        return amount\n\n"
        "    def format_receipt(self, amount: int) -> str:\n"
        "        return str(amount)\n"
    )
    commit_file(repo, "src/pay.py", initial_code, "feat: add PaymentService")

    fixed_code = initial_code.replace(
        "return amount",
        "return max(0, amount)",
    )
    commit_file(repo, "src/pay.py", fixed_code, "fix: prevent negative charge (#88)")

    runner = CliRunner()
    assert runner.invoke(app, ["scan", str(repo)]).exit_code == 0

    # Pin a class-level rule (should fire when modifying any method of PaymentService)
    # and a method-level rule on charge.
    assert (
        runner.invoke(
            app,
            [
                "pin",
                "src/pay.py::PaymentService.charge",
                "Never allow negative or zero charges without idempotency key",
                "--repo",
                str(repo),
            ],
        ).exit_code
        == 0
    )

    # 1. Clean working tree & staging area -> exit 0 even with --strict.
    clean_res = runner.invoke(app, ["check", "--staged", "--strict", "--repo", str(repo)])
    assert clean_res.exit_code == 0, clean_res.output

    # 2. Unstaged edit to `charge`:
    #    - `--staged --strict` should exit 0 (nothing staged yet).
    #    - unstaged `--strict` should exit 1 (warning matched).
    edited_charge = fixed_code.replace("return max(0, amount)", "return amount - 1")
    (repo / "src/pay.py").write_text(edited_charge, encoding="utf-8")

    staged_before_add = runner.invoke(app, ["check", "--staged", "--strict", "--repo", str(repo)])
    assert staged_before_add.exit_code == 0, staged_before_add.output

    unstaged_strict = runner.invoke(app, ["check", "--strict", "--repo", str(repo)])
    assert unstaged_strict.exit_code == 1, unstaged_strict.output
    assert "#88" in unstaged_strict.output
    assert "idempotency" in unstaged_strict.output

    # 3. Stage the edit to `charge`:
    #    - `check --staged` (non-strict) prints warnings and exits 0.
    #    - `check --staged --strict` prints warnings and exits 1 (pre-commit hook behavior).
    git(repo, "add", "src/pay.py")

    staged_non_strict = runner.invoke(app, ["check", "--staged", "--repo", str(repo)])
    assert staged_non_strict.exit_code == 0, staged_non_strict.output
    assert "#88" in staged_non_strict.output
    assert "idempotency" in staged_non_strict.output

    staged_strict = runner.invoke(app, ["check", "--staged", "--strict", "--repo", str(repo)])
    assert staged_strict.exit_code == 1, staged_strict.output
    assert "#88" in staged_strict.output
    assert "idempotency" in staged_strict.output

    # 4. Reset, stage ONLY a clean edit to `format_receipt`, then make an UNSTAGED edit
    #    to `charge` on disk. `--staged --strict` must inspect the staged blob and exit 0!
    git(repo, "reset", "--hard", "HEAD")
    edited_receipt = fixed_code.replace("return str(amount)", 'return f"${amount}"')
    (repo / "src/pay.py").write_text(edited_receipt, encoding="utf-8")
    git(repo, "add", "src/pay.py")

    # Now dirty `charge` in working tree only (unstaged).
    dirty_both = edited_receipt.replace("return max(0, amount)", "return amount")
    (repo / "src/pay.py").write_text(dirty_both, encoding="utf-8")

    staged_clean_only = runner.invoke(app, ["check", "--staged", "--strict", "--repo", str(repo)])
    assert staged_clean_only.exit_code == 0, staged_clean_only.output


def test_check_works_with_pinned_rules_without_sqlite_db(tmp_path: Path) -> None:
    """`scarfile check` still enforces `.scarfile/rules.json` even before `scarfile scan`."""
    repo = init_repo(tmp_path / "rules_only_repo")
    commit_file(
        repo,
        "src/db.py",
        "class Repo:\n    def delete_all(self) -> None:\n        pass\n",
        "feat: add Repo",
    )

    runner = CliRunner()
    # Pin rule on enclosing class Repo (without running `scarfile scan`).
    pin_res = runner.invoke(
        app,
        [
            "pin",
            "src/db.py::Repo",
            "All Repo mutations must run inside a transaction",
            "--repo",
            str(repo),
        ],
    )
    assert pin_res.exit_code == 0, pin_res.output

    # Modify method inside Repo and stage it.
    (repo / "src/db.py").write_text(
        "class Repo:\n    def delete_all(self) -> None:\n        return None\n",
        encoding="utf-8",
    )
    git(repo, "add", "src/db.py")

    # Class-level pinned rule fires when editing Repo.delete_all!
    check_res = runner.invoke(app, ["check", "--staged", "--strict", "--repo", str(repo)])
    assert check_res.exit_code == 1, check_res.output
    assert "transaction" in check_res.output
