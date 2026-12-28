"""Tests for symbols in Java files."""

from __future__ import annotations

from symbol_helpers import spans


def test_types_and_nested_types() -> None:
    source = """\
package app;

@Entity
public class Cache<K, V> extends Base {
    private int size = 1;

    static class Entry {}

    interface Loader {}
}

record Point(int x, int y) {}

enum Mode { FAST, SLOW }

@interface Beta {}
"""
    assert spans(source, "Cache.java") == {
        "Cache": ("class", 3, 10),
        "Cache.Entry": ("class", 7, 7),
        "Cache.Loader": ("interface", 9, 9),
        "Point": ("record", 12, 12),
        "Mode": ("enum", 14, 14),
        "Beta": ("annotation", 16, 16),
    }
