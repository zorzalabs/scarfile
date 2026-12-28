"""Tests for symbols in Rust files."""

from __future__ import annotations

from symbol_helpers import spans


def test_functions_and_types() -> None:
    source = """\
pub struct Walk {
    depth: usize,
}

enum Mode { Fast, Slow }

union Bits { int: u32, float: f32 }

pub type Result<T> = std::result::Result<T, Error>;

pub async fn walk<P: AsRef<Path>>(path: P) -> Result<Walk> {
    todo!()
}
"""
    assert spans(source, "walk.rs") == {
        "Walk": ("struct", 1, 3),
        "Mode": ("enum", 5, 5),
        "Bits": ("union", 7, 7),
        "Result": ("type", 9, 9),
        "walk": ("function", 11, 13),
    }


def test_functions_inside_functions() -> None:
    source = """\
fn outer() {
    fn inner() {}
    inner()
}
"""
    assert spans(source, "a.rs") == {
        "outer": ("function", 1, 4),
        "outer.inner": ("function", 2, 2),
    }


def test_plain_values_are_not_symbols() -> None:
    source = "const LIMIT: usize = 3;\nstatic NAME: &str = \"rg\";\nstruct A;\n"
    assert spans(source, "a.rs") == {"A": ("struct", 3, 3)}
