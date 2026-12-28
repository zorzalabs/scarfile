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


def test_methods_and_constructors_with_their_annotations() -> None:
    source = """\
class Cache {
    static { load(); }

    Cache() {}

    @Override
    @SuppressWarnings("unchecked")
    public <T> T get(String key) {
        return null;
    }
}

interface Loader {
    String load(String key);

    default int size() { return 0; }
}

record Point(int x) {
    Point { check(x); }
}

enum Mode {
    FAST;

    Mode() {}

    int cost() { return 1; }
}

@interface Beta {
    String since() default "";
}
"""
    symbols = spans(source, "Cache.java")
    assert {name: found for name, found in symbols.items() if "." in name} == {
        "Cache.Cache": ("constructor", 4, 4),
        "Cache.get": ("method", 6, 10),
        "Loader.load": ("method", 14, 14),
        "Loader.size": ("method", 16, 16),
        "Point.Point": ("constructor", 20, 20),
        "Mode.Mode": ("constructor", 26, 26),
        "Mode.cost": ("method", 28, 28),
        "Beta.since": ("method", 32, 32),
    }
