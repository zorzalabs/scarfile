"""Fingerprints and storage of reviewed scars."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from scarfile.reviews import Review, ReviewStore, fingerprint
from scarfile.store import BrokenFileError

SOURCE = "class Auth:\n    def verify(self):\n        return True\n\n\ndef load():\n    return 1\n"

REVIEW = Review(
    commit_hash="a" * 40,
    file_path="auth.py",
    symbol_id="auth.py::load",
    fingerprint="1234",
    reason="Only the log text changed",
    created_at="2026-12-29T10:00:00+00:00",
)


def _print_of(source: str, symbol: str) -> str:
    return fingerprint(source, "auth.py", f"auth.py::{symbol}" if symbol else "")


def test_only_changes_inside_the_symbol_change_its_fingerprint() -> None:
    other = SOURCE.replace("return True", "return False")

    assert _print_of(other, "load") == _print_of(SOURCE, "load")
    for symbol in ("Auth.verify", "Auth", ""):
        assert _print_of(other, symbol) != _print_of(SOURCE, symbol), symbol


def test_moving_a_symbol_keeps_its_fingerprint() -> None:
    assert _print_of("import os\n\n\n" + SOURCE, "load") == _print_of(SOURCE, "load")


def test_line_endings_and_trailing_spaces_do_not_count() -> None:
    windows = SOURCE.replace("\n", "  \r\n")

    for symbol in ("load", ""):
        assert _print_of(windows, symbol) == _print_of(SOURCE, symbol)


def test_indentation_counts() -> None:
    deeper = SOURCE.replace("    return 1", "        return 1")

    assert _print_of(deeper, "load") != _print_of(SOURCE, "load")


def test_the_plain_name_covers_every_overload() -> None:
    source = "class A {\n  void run(int a) { one(); }\n  void run(String a) { two(); }\n}\n"
    before = fingerprint(source, "A.java", "A.java::A.run")

    for old in ("one", "two"):
        assert fingerprint(source.replace(old, "three"), "A.java", "A.java::A.run") != before


def test_reviews_survive_saving(tmp_path: Path) -> None:
    store = ReviewStore(tmp_path / ".scarfile" / "reviews.json")
    store.add([REVIEW])

    assert store.load() == [REVIEW]
    assert b"\r" not in store.path.read_bytes()


def test_a_new_review_replaces_the_old_one_for_the_same_scar(tmp_path: Path) -> None:
    store = ReviewStore(tmp_path / "reviews.json")
    other = replace(REVIEW, commit_hash="b" * 40)
    newer = replace(REVIEW, fingerprint="5678")
    store.add([REVIEW, other])
    store.add([newer])

    assert store.load() == [newer, other]


def test_a_broken_file_is_named(tmp_path: Path) -> None:
    path = tmp_path / "reviews.json"
    path.write_text("<<<<<<< HEAD\n", encoding="utf-8")

    with pytest.raises(BrokenFileError, match=r"reviews.json has an unresolved merge conflict"):
        ReviewStore(path).load()
