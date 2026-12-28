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


def test_variables_that_hold_a_lambda_or_an_anonymous_class() -> None:
    source = """\
class Adapters {
    @Deprecated
    static final Adapter<Bits> BITS = new Adapter<Bits>() {
        public Bits read(Reader in) { return null; }
    };
    static final Adapter<Url> URL = new UrlAdapter();
    static final Supplier<Bits> EMPTY = () -> null;
    int size = 3;

    void run() {
        Runnable stop = () -> {};
        queue.add(new Task() {
            public void call() {}
        });
    }
}
"""
    assert spans(source, "Adapters.java") == {
        "Adapters": ("class", 1, 16),
        "Adapters.BITS": ("class", 2, 5),
        "Adapters.BITS.read": ("method", 4, 4),
        "Adapters.EMPTY": ("function", 7, 7),
        "Adapters.run": ("method", 10, 15),
        "Adapters.run.stop": ("function", 11, 11),
        "Adapters.run.call": ("method", 13, 13),
    }


def test_anonymous_class_with_a_call_behind_it() -> None:
    source = """\
class Adapters {
    static final Adapter<Url> URL =
        new Adapter<Url>() {
            Url read(Reader in) { return null; }
        }.nullSafe().lenient();
    static final String NAME = url.toString();
}
"""
    assert spans(source, "Adapters.java") == {
        "Adapters": ("class", 1, 7),
        "Adapters.URL": ("class", 2, 5),
        "Adapters.URL.read": ("method", 4, 4),
    }


def test_enum_constants_with_their_own_methods() -> None:
    source = """\
enum Policy {
    DEFAULT {
        String apply(Long value) { return null; }
    },
    NONE;
}
"""
    assert spans(source, "Policy.java") == {
        "Policy": ("enum", 1, 6),
        "Policy.DEFAULT": ("class", 2, 4),
        "Policy.DEFAULT.apply": ("method", 3, 3),
    }


def test_overloads_are_told_apart_by_their_parameter_types() -> None:
    source = """\
class Gson {
    Gson() {}
    Gson(Builder builder) {}
    String toJson(Object src) { return ""; }
    <T extends Comparable<T>> void toJson(final java.util.Map<String, List<T>> map, @Nullable Type type) {}
    void toJson(Map.Entry<K, V>[] entries, int counts[], String... rest) {}
    void close() {}
}
"""
    assert list(spans(source, "Gson.java")) == [
        "Gson",
        "Gson.Gson()",
        "Gson.Gson(Builder)",
        "Gson.toJson(Object)",
        "Gson.toJson(Map,Type)",
        "Gson.toJson(Entry[],int[],String[])",
        "Gson.close",
    ]


def test_long_parameter_lists_are_cut() -> None:
    source = """\
class Gson {
    Gson(int a, int b, int c, int d, int e) {}
    Gson(int a, int b, int c, int d, int e, int f) {}
}
"""
    assert list(spans(source, "Gson.java")) == [
        "Gson",
        "Gson.Gson(int,int,int,int,int)",
        "Gson.Gson(int,int,int,+3)",
    ]


def test_a_name_used_once_stays_short_when_its_parameters_change() -> None:
    before = spans("class A { void run(int a) {} }", "A.java")
    after = spans("class A { void run(int a, long b) {} }", "A.java")
    assert list(before) == list(after) == ["A", "A.run"]


def test_symbols_inside_an_overload_use_its_full_name() -> None:
    source = """\
class A {
    void add(int x) {
        Runnable undo = () -> {};
    }
    void add(long x) {
        Runnable undo = () -> {};
    }
}
"""
    assert list(spans(source, "A.java")) == [
        "A",
        "A.add(int)",
        "A.add(int).undo",
        "A.add(long)",
        "A.add(long).undo",
    ]


def test_same_method_in_two_classes_is_not_an_overload() -> None:
    source = "class A { void run(int a) {} }\nclass B { void run(long b) {} }\n"
    assert list(spans(source, "A.java")) == ["A", "A.run", "B", "B.run"]
