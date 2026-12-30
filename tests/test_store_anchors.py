"""Tests for remembering which symbols a commit changed."""

from __future__ import annotations

from pathlib import Path

from scarfile.store import AnchorRecord, ScarStore

ANCHOR = AnchorRecord("a" * 40, "b" * 40, "old.py", "new.py", ("new.py::f", "new.py::g"))


def test_anchors_come_back_as_they_were_saved(tmp_path: Path) -> None:
    generated = AnchorRecord("c" * 40, "", "gen.py", "gen.py", is_generated=True)
    with ScarStore(tmp_path / "scarfile.db") as store:
        store.upsert_anchors([ANCHOR, generated])
        store.upsert_anchors([ANCHOR])
    with ScarStore(tmp_path / "scarfile.db") as store:
        assert store.get_anchors() == [ANCHOR, generated]


def test_clear_forgets_the_anchors(tmp_path: Path) -> None:
    with ScarStore(tmp_path / "scarfile.db") as store:
        store.upsert_anchors([ANCHOR])
        store.clear()
        assert store.get_anchors() == []
