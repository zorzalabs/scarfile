"""Integration and unit tests for Tree-sitter AST anchoring and diff hunk mapping."""

from __future__ import annotations

from pathlib import Path

from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.ast_anchor import (
    DiffHunkRange,
    extract_symbols,
    map_diff_to_symbols,
    map_line_ranges_to_symbols,
    parse_diff_hunks,
)
from scarfile.cli import app
from scarfile.git_miner import mine_repository
from scarfile.store import DEFAULT_DB_RELATIVE_PATH, ScarStore


def test_extract_python_top_level_and_nested_symbols() -> None:
    """Extract Python functions, decorators, classes, methods, and nested symbols."""
    source = """\
@cached
def parse_token(raw: str) -> str:
    def normalize(value: str) -> str:
        return value.strip()
    return normalize(raw)


class AuthService:
    @staticmethod
    async def verify(token: str) -> bool:
        return bool(token)

    class Session:
        def refresh(self) -> None:
            pass
"""
    symbols = extract_symbols(source, "src/auth.py")
    by_id = {sym.symbol_id: sym for sym in symbols}

    assert set(by_id) == {
        "src/auth.py::parse_token",
        "src/auth.py::parse_token.normalize",
        "src/auth.py::AuthService",
        "src/auth.py::AuthService.verify",
        "src/auth.py::AuthService.Session",
        "src/auth.py::AuthService.Session.refresh",
    }

    # Decorator line 1 should be included in parse_token's start_line.
    assert by_id["src/auth.py::parse_token"].start_line == 1
    assert by_id["src/auth.py::parse_token"].end_line == 5
    assert by_id["src/auth.py::parse_token"].kind == "function"

    assert by_id["src/auth.py::parse_token.normalize"].start_line == 3
    assert by_id["src/auth.py::parse_token.normalize"].end_line == 4

    assert by_id["src/auth.py::AuthService"].kind == "class"
    assert by_id["src/auth.py::AuthService.verify"].kind == "method"
    assert by_id["src/auth.py::AuthService.verify"].start_line == 9
    assert by_id["src/auth.py::AuthService.verify"].end_line == 11
    assert by_id["src/auth.py::AuthService.Session.refresh"].kind == "method"


def test_extract_typescript_tsx_and_js_jsx_symbols() -> None:
    """Extract symbols from .ts, .tsx, .js, and .jsx files."""
    ts_source = """\
export function calculateTax(amount: number): number {
    return amount * 0.2;
}

export const formatCurrency = (amount: number): string => {
    return `$${amount.toFixed(2)}`;
};

export class BillingEngine {
    async charge(cents: number): Promise<boolean> {
        const validate = (n: number) => n > 0;
        return validate(cents);
    }

    onRetry = () => {
        return true;
    };
}
"""
    ts_symbols = {sym.symbol_id: sym for sym in extract_symbols(ts_source, "src/billing.ts")}
    assert {
        "src/billing.ts::calculateTax",
        "src/billing.ts::formatCurrency",
        "src/billing.ts::BillingEngine",
        "src/billing.ts::BillingEngine.charge",
        "src/billing.ts::BillingEngine.charge.validate",
        "src/billing.ts::BillingEngine.onRetry",
    }.issubset(ts_symbols)
    assert ts_symbols["src/billing.ts::BillingEngine"].kind == "class"
    assert ts_symbols["src/billing.ts::BillingEngine.charge"].kind == "method"
    assert ts_symbols["src/billing.ts::BillingEngine.onRetry"].kind == "method"

    tsx_source = """\
export function CheckoutButton({ disabled }: { disabled: boolean }) {
    return <button disabled={disabled}>Pay</button>;
}

export const PriceTag = ({ value }: { value: number }) => <span>{value}</span>;
"""
    tsx_ids = {sym.symbol_id for sym in extract_symbols(tsx_source, "web/Checkout.tsx")}
    assert tsx_ids == {
        "web/Checkout.tsx::CheckoutButton",
        "web/Checkout.tsx::PriceTag",
    }

    js_source = """\
function helper(x) {
    return x + 1;
}

class LegacyClient {
    send(payload) {
        return payload;
    }
}
"""
    js_ids = {sym.symbol_id for sym in extract_symbols(js_source, "legacy/client.js")}
    assert js_ids == {
        "legacy/client.js::helper",
        "legacy/client.js::LegacyClient",
        "legacy/client.js::LegacyClient.send",
    }

    jsx_source = """\
export function Banner({ title }) {
    return <header>{title}</header>;
}
"""
    jsx_ids = {sym.symbol_id for sym in extract_symbols(jsx_source, "legacy/Banner.jsx")}
    assert jsx_ids == {"legacy/Banner.jsx::Banner"}


def test_graceful_fallback_for_unsupported_extensions_and_unreadable_code() -> None:
    """Unsupported extensions and code without a clear symbol return empty lists safely."""
    assert extract_symbols("key: value\n", "config/settings.yaml") == []
    assert extract_symbols("# Title\nBody\n", "README.md") == []
    assert extract_symbols("", "src/empty.py") == []

    broken_ts = "export function bad( { return 1; }\n"
    assert extract_symbols(broken_ts, "src/broken.ts") == []


def test_diff_hunk_mapping_precision_for_u0_u3_and_deletions() -> None:
    """Diff hunk mapping resolves only modified symbols without bleeding into context."""
    source = """\
def alpha():
    return 1

def beta():
    x = 2
    return x

def gamma():
    return 3
"""
    # Standard -U3 diff modifies only beta(), while alpha() and gamma() appear as context lines.
    u3_diff = """\
diff --git a/mod.py b/mod.py
--- a/mod.py
+++ b/mod.py
@@ -2,7 +2,8 @@ def alpha():
     return 1
 
 def beta():
-    return 2
+    x = 2
+    return x
 
 def gamma():
     return 3
"""
    ranges = parse_diff_hunks(u3_diff)
    assert ranges == [DiffHunkRange(start_line=5, end_line=6)]

    matched = map_diff_to_symbols(source, "mod.py", u3_diff)
    assert [s.symbol_id for s in matched] == ["mod.py::beta"]

    # Pure deletion inside beta() (deleting line 6 from previous version, leaving 5 lines).
    pure_del_diff = """\
@@ -6,1 +5,0 @@ def beta():
-    old_line = 0
"""
    del_matched = map_diff_to_symbols(source, "mod.py", pure_del_diff)
    assert [s.symbol_id for s in del_matched] == ["mod.py::beta"]

    # Module-level edit outside any symbol yields empty list (file-level fallback).
    module_source = "CONST = 42\n\ndef beta():\n    return 1\n"
    symbols = extract_symbols(module_source, "mod.py")
    assert map_line_ranges_to_symbols(symbols, [(1, 1)], source=module_source) == []


def test_scan_populates_ast_symbol_ids_and_filters_noise(tmp_path: Path) -> None:
    """End-to-end `scarfile scan` anchors Python/TS/renamed commits and skips noisy commits."""
    repo = init_repo(tmp_path / "ast_scan_repo")

    commit_file(
        repo,
        "src/auth.py",
        (
            "class AuthService:\n"
            "    def login(self, user: str) -> bool:\n"
            "        return bool(user)\n\n"
            "    def verify(self, token: str) -> bool:\n"
            "        return bool(token)\n"
        ),
        "feat: add AuthService",
    )
    commit_file(
        repo,
        "web/cart.ts",
        (
            "export class Cart {\n"
            "  applyDiscount(total: number): number {\n"
            "    return total;\n"
            "  }\n"
            "}\n"
        ),
        "feat: add Cart class",
    )
    commit_file(repo, "config.yaml", "timeout: 5\n", "chore: add config")

    # Bugfix in Python method AuthService.verify
    py_fix = commit_file(
        repo,
        "src/auth.py",
        (
            "class AuthService:\n"
            "    def login(self, user: str) -> bool:\n"
            "        return bool(user)\n\n"
            "    def verify(self, token: str) -> bool:\n"
            "        return bool(token and token.strip())\n"
        ),
        "fix: reject whitespace-only tokens in verify (#101)",
    )

    # Bugfix in TypeScript method Cart.applyDiscount
    ts_fix = commit_file(
        repo,
        "web/cart.ts",
        (
            "export class Cart {\n"
            "  applyDiscount(total: number): number {\n"
            "    return Math.max(0, total - 10);\n"
            "  }\n"
            "}\n"
        ),
        "fix: clamp negative cart totals after discount (#102)",
    )

    # Bugfix on unsupported file extension -> should fall back to file-level (symbol_id == "")
    yaml_fix = commit_file(
        repo,
        "config.yaml",
        "timeout: 30\n",
        "fix: increase timeout to avoid production outage",
    )

    # Rename web/cart.ts -> web/billing_cart.ts after the bugfix
    git(repo, "mv", "web/cart.ts", "web/billing_cart.ts")
    git(repo, "commit", "-m", "refactor: rename cart module")

    # Noise commits that MUST NOT create invariants
    commit_file(
        repo,
        "src/auth.py",
        (
            "class AuthService:\n"
            '    """Auth service."""\n'
            "    def login(self, user: str) -> bool:\n"
            "        return bool(user)\n\n"
            "    def verify(self, token: str) -> bool:\n"
            "        return bool(token and token.strip())\n"
        ),
        "fix: typo in AuthService docstring",
    )
    commit_file(
        repo,
        "src/auth.py",
        (
            "class AuthService:\n"
            '    """Authentication service."""\n'
            "    def login(self, user: str) -> bool:\n"
            "        return bool(user)\n\n"
            "    def verify(self, token: str) -> bool:\n"
            "        return bool(token and token.strip())\n"
        ),
        "style: fix ruff formatting in auth.py",
    )
    commit_file(
        repo,
        "README.md",
        "# Docs\nFixed broken link.\n",
        "fix: broken link in README (#202)",
    )

    runner = CliRunner()
    scan_res = runner.invoke(app, ["scan", str(repo)])
    assert scan_res.exit_code == 0, scan_res.output

    db_path = repo / DEFAULT_DB_RELATIVE_PATH
    assert db_path.exists()

    with ScarStore(db_path) as store:
        auth_invs = store.get_invariants_for_file("src/auth.py")
        assert len(auth_invs) == 1
        assert auth_invs[0].invariant.commit_hash == py_fix
        assert auth_invs[0].invariant.symbol_id == "src/auth.py::AuthService.verify"

        # Renamed TS file should anchor using the canonical (renamed) file path!
        ts_invs = store.get_invariants_for_file("web/billing_cart.ts")
        assert len(ts_invs) == 1
        assert ts_invs[0].invariant.commit_hash == ts_fix
        assert ts_invs[0].invariant.symbol_id == "web/billing_cart.ts::Cart.applyDiscount"

        # Unsupported YAML file falls back cleanly to file-level anchoring.
        yaml_invs = store.get_invariants_for_file("config.yaml")
        assert len(yaml_invs) == 1
        assert yaml_invs[0].invariant.commit_hash == yaml_fix
        assert yaml_invs[0].invariant.symbol_id == ""

        # Docs-only noise commit must not have generated an invariant.
        assert store.get_invariants_for_file("README.md") == []

    # Direct mine_repository without resolver stays decoupled and also filters noise.
    raw_mine = mine_repository(repo)
    assert all(inv.file_path != "README.md" for inv in raw_mine.invariants)
    assert all("typo" not in inv.summary.lower() for inv in raw_mine.invariants)
