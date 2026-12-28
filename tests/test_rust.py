"""Tests for symbols in Rust files."""

from __future__ import annotations

import pytest
from symbol_helpers import spans

from scarfile.ast_anchor import extract_symbols, map_line_ranges_to_symbols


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


def test_impl_methods_are_named_after_their_type() -> None:
    source = """\
struct Walk<P> { path: P }

impl<P: AsRef<Path>> Walk<P> {
    const DEPTH: usize = 3;

    pub fn new(path: P) -> Self {
        Walk { path }
    }
}

impl<P> Iterator for Walk<P> {
    type Item = Entry;
    fn next(&mut self) -> Option<Entry> { None }
}
"""
    symbols = extract_symbols(source, "walk.rs")
    assert [(s.qualname, s.kind, s.start_line, s.end_line) for s in symbols] == [
        ("Walk", "struct", 1, 1),
        ("Walk", "impl", 3, 9),
        ("Walk.new", "method", 6, 8),
        ("Walk", "impl", 11, 14),
        ("Walk.Item", "type", 12, 12),
        ("Walk.next", "method", 13, 13),
    ]


def test_impl_block_belongs_to_its_type_between_the_methods() -> None:
    source = "struct A;\n\nimpl A {\n    const N: u8 = 1;\n    fn f() {}\n}\n"
    symbols = extract_symbols(source, "a.rs")
    touched = map_line_ranges_to_symbols(symbols, [(1, 1), (4, 4)])
    assert [s.symbol_id for s in touched] == ["a.rs::A"]


@pytest.mark.parametrize(
    ("header", "type_name"),
    [
        ("impl Read for &'a mut Reader", "Reader"),
        ("impl fmt::Display for walk::Error", "Error"),
        ("impl<T> Read for Box<dyn Source<T>>", "Box"),
        ("impl dyn Source + Send", "Source"),
        ("impl dyn Source", "Source"),
        ("impl Bytes for u8", "u8"),
        ("impl<T: Read> Read for (T, T)", "Read"),
        ("impl io::Read for [u8]", "Read"),
    ],
)
def test_impl_header_gives_the_type_name(header: str, type_name: str) -> None:
    assert set(spans(f"{header} {{ fn go() {{}} }}", "a.rs")) == {type_name, f"{type_name}.go"}


def test_trait_methods_with_and_without_a_body() -> None:
    source = """\
pub trait Matcher {
    type Error;

    fn find(&self, text: &[u8]) -> Option<Match>;

    fn is_match(&self, text: &[u8]) -> bool {
        self.find(text).is_some()
    }
}
"""
    assert spans(source, "matcher.rs") == {
        "Matcher": ("trait", 1, 9),
        "Matcher.find": ("method", 4, 4),
        "Matcher.is_match": ("method", 6, 8),
    }


def test_functions_declared_in_an_extern_block() -> None:
    source = 'extern "C" {\n    fn isatty(fd: i32) -> i32;\n}\n'
    assert spans(source, "libc.rs") == {"isatty": ("function", 2, 2)}


def test_inline_modules_scope_their_items() -> None:
    source = """\
mod walk;

mod imp {
    pub struct Dir;

    impl Dir {
        fn open() {}
    }
}
"""
    assert spans(source, "lib.rs") == {
        "imp": ("module", 3, 9),
        "imp.Dir": ("impl", 6, 8),
        "imp.Dir.open": ("method", 7, 7),
    }


def test_macros() -> None:
    source = "macro_rules! err {\n    ($($tt:tt)*) => { Err(From::from(format!($($tt)*))) };\n}\n"
    assert spans(source, "macros.rs") == {"err": ("macro", 1, 3)}
