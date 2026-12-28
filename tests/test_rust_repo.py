"""End-to-end tests on a repository of Rust code."""

from __future__ import annotations

from pathlib import Path

from git_helpers import commit_file, git, init_repo
from typer.testing import CliRunner

from scarfile.checker import check_repository
from scarfile.cli import app
from scarfile.store import DEFAULT_DB_RELATIVE_PATH, ScarStore

WALK_V1 = """\
pub struct Walk {
    depth: usize,
}

impl Walk {
    pub fn new() -> Walk {
        Walk { depth: 0 }
    }
}

impl Iterator for Walk {
    type Item = usize;

    #[inline]
    fn next(&mut self) -> Option<usize> {
        self.depth -= 1;
        Some(self.depth)
    }
}
"""
WALK_V2 = WALK_V1.replace(
    "        self.depth -= 1;\n",
    "        if self.depth == 0 {\n            return None;\n        }\n        self.depth -= 1;\n",
)


def _rust_repo(path: Path) -> tuple[Path, str]:
    """Return a scanned repo where `Walk.next` was fixed once, and the fix's hash."""
    repo = init_repo(path)
    commit_file(repo, "src/walk.rs", WALK_V1, "feat: add walk")
    fix = commit_file(repo, "src/walk.rs", WALK_V2, "fix: underflow at the end of a walk")
    result = CliRunner().invoke(app, ["scan", str(repo)])
    assert result.exit_code == 0, result.output
    return repo, fix


def _stage(repo: Path, content: str) -> None:
    (repo / "src/walk.rs").write_text(content, encoding="utf-8")
    git(repo, "add", "src/walk.rs")


def test_scan_anchors_a_rust_fix_to_its_method(tmp_path: Path) -> None:
    repo, fix = _rust_repo(tmp_path / "rust_repo")

    with ScarStore(repo / DEFAULT_DB_RELATIVE_PATH) as store:
        scars = store.get_invariants_for_file("src/walk.rs")

    assert [(s.invariant.symbol_id, s.invariant.commit_hash) for s in scars] == [
        ("src/walk.rs::Walk.next", fix)
    ]


def test_check_warns_when_only_the_attribute_changes(tmp_path: Path) -> None:
    repo, fix = _rust_repo(tmp_path / "rust_repo")

    _stage(repo, WALK_V2.replace("depth: 0", "depth: 1"))
    assert not check_repository(repo, staged=True).has_warnings

    _stage(repo, WALK_V2.replace("#[inline]", "#[inline(never)]"))
    warnings = check_repository(repo, staged=True).warnings
    assert [(w.symbol_id, w.commit_hash) for w in warnings] == [("src/walk.rs::Walk.next", fix)]


def test_rule_pinned_to_a_rust_type_covers_every_impl_block(tmp_path: Path) -> None:
    repo, _ = _rust_repo(tmp_path / "rust_repo")
    pinned = CliRunner().invoke(
        app, ["pin", "src/walk.rs::Walk", "A walk must end", "--repo", str(repo)]
    )
    assert pinned.exit_code == 0, pinned.output

    for before, after in (("depth: 0", "depth: 1"), ("type Item = usize", "type Item = u64")):
        _stage(repo, WALK_V2.replace(before, after))
        warnings = check_repository(repo, staged=True).warnings
        assert "A walk must end" in [w.message for w in warnings]
