"""Tests for comparing symbol IDs."""

from __future__ import annotations

import pytest

from scarfile.store import canonicalize_symbol_id, symbol_matches
from scarfile.symbol_names import (
    TouchedSymbols,
    ancestor_symbol_ids,
    is_same_symbol,
    plain_id,
)


def test_ancestors_from_the_outside_in() -> None:
    assert ancestor_symbol_ids("a.py::A.B.c") == ["a.py::A", "a.py::A.B"]
    assert ancestor_symbol_ids("a.py::run") == []
    assert ancestor_symbol_ids("a.py") == []


def test_ancestors_include_the_plain_name_of_an_overload() -> None:
    assert ancestor_symbol_ids("A.java::A.add(int).call") == [
        "A.java::A",
        "A.java::A.add(int)",
        "A.java::A.add",
    ]


def test_parentheses_in_a_path_are_not_an_overload() -> None:
    assert plain_id("app/(shop)/page.tsx::Page") == "app/(shop)/page.tsx::Page"


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("A.java::A.add", "A.java::A.add", True),
        ("A.java::A.add(int)", "A.java::A.add", True),
        ("A.java::A.add", "A.java::A.add(int)", True),
        ("A.java::A.add(int)", "A.java::A.add(long)", False),
        ("A.java::A.add()", "A.java::A.add(int)", False),
        ("A.java::A.add(int)", "A.java::A.remove", False),
        ("A.java::A.add(int)", "B.java::A.add", False),
    ],
)
def test_the_plain_name_stands_for_every_overload(first: str, second: str, same: bool) -> None:
    assert is_same_symbol(first, second) is same


def test_a_change_to_one_overload_leaves_out_the_others() -> None:
    touched = TouchedSymbols(["A.java::A.add(int)"])

    for applies in ("", "A.java::A", "A.java::A.add", "A.java::A.add(int)"):
        assert touched.is_covered_by(applies), applies
    for other in ("A.java::A.add(long)", "A.java::A.remove", "A.java::B"):
        assert not touched.is_covered_by(other), other


def test_an_overload_keeps_its_scars_when_the_others_are_removed() -> None:
    assert TouchedSymbols(["A.java::A.add"]).is_covered_by("A.java::A.add(int)")


@pytest.mark.parametrize("wanted", ["add", "A.add", "add(int,int)", "A.add(int, int)", "add(int, int)"])
def test_an_overload_is_found_by_its_plain_and_its_full_name(wanted: str) -> None:
    assert symbol_matches("A.java::A.add(int,int)", "A.java", wanted)
    assert not symbol_matches("A.java::A.remove(int,int)", "A.java", wanted)


def test_spaces_after_commas_do_not_matter() -> None:
    assert canonicalize_symbol_id("A.java", "A.add(int, int)") == "A.java::A.add(int,int)"
