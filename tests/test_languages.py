"""Tests for per-language symbol extraction."""

from __future__ import annotations

import pytest
from symbol_helpers import spans

from scarfile.languages import LANGUAGES, LanguageSpec, language_for_file, parser_for


def test_typescript_decorators_count_as_part_of_the_symbol() -> None:
    source = """\
@Injectable()
@Trace()
class Session {
    @Retry(3)
    refresh() {
        return 1;
    }
}
"""
    assert spans(source, "session.ts") == {
        "Session": ("class", 1, 8),
        "Session.refresh": ("method", 4, 7),
    }


def test_typescript_abstract_generator_and_class_expression() -> None:
    source = """\
abstract class Base {
    run(): void {}
}

function* ids() {
    yield 1;
}

const Impl = class {
    stop() {}
};
"""
    assert spans(source, "base.ts") == {
        "Base": ("class", 1, 3),
        "Base.run": ("method", 2, 2),
        "ids": ("function", 5, 7),
        "Impl": ("class", 9, 11),
        "Impl.stop": ("method", 10, 10),
    }


def test_typescript_plain_values_are_not_symbols() -> None:
    source = "const limit = 3;\nclass A {\n    size = 1;\n}\n"
    assert spans(source, "a.ts") == {"A": ("class", 2, 4)}


def test_every_registered_extension_belongs_to_one_language() -> None:
    extensions = [ext for spec in LANGUAGES for ext in spec.extensions]
    assert len(extensions) == len(set(extensions))
    for spec in LANGUAGES:
        for ext in spec.extensions:
            assert language_for_file(f"src/file{ext}") is spec


def test_file_extension_lookup_ignores_case_and_unknown_types() -> None:
    assert language_for_file("SRC/MAIN.PY") is language_for_file("src/main.py")
    assert language_for_file("notes.md") is None
    assert language_for_file("Makefile") is None


@pytest.mark.parametrize("spec", LANGUAGES, ids=lambda spec: spec.key)
def test_every_grammar_loads_with_the_installed_tree_sitter(spec: LanguageSpec) -> None:
    root = parser_for(spec).parse(b"").root_node
    assert not root.has_error
    assert spec.collect_symbols(root, "empty") == []


def test_go_functions() -> None:
    source = """\
package main

func main() {
	run()
}

func Map[T any](items []T) []T {
	return items
}
"""
    assert spans(source, "main.go") == {
        "main": ("function", 3, 5),
        "Map": ("function", 7, 9),
    }


def test_go_types_including_groups_and_aliases() -> None:
    source = """\
package main

type Server struct {
	addr string
}

type (
	ID    int
	Names = []string
)

type Stack[T any] struct{ items []T }
"""
    assert spans(source, "main.go") == {
        "Server": ("type", 3, 5),
        "ID": ("type", 8, 8),
        "Names": ("type", 9, 9),
        "Stack": ("type", 12, 12),
    }


def test_go_methods_are_named_after_their_receiver() -> None:
    source = """\
package main

func (s *Server) Start() error {
	return nil
}

func (Server) Name() string { return "" }

func (c *Client) Start() error { return nil }
"""
    assert spans(source, "main.go") == {
        "Server.Start": ("method", 3, 5),
        "Server.Name": ("method", 7, 7),
        "Client.Start": ("method", 9, 9),
    }


def test_go_generic_receivers_drop_their_type_parameters() -> None:
    source = """\
package main

func (s *Stack[T]) Push(v T) {}

func (p Pair[K, V]) Key() K { return p.k }
"""
    assert set(spans(source, "main.go")) == {"Stack.Push", "Pair.Key"}


def test_go_interface_methods() -> None:
    source = """\
package main

type Store interface {
	io.Closer
	Get(key string) (string, error)
	Put(key, value string) error
}
"""
    assert spans(source, "store.go") == {
        "Store": ("type", 3, 7),
        "Store.Get": ("method", 5, 5),
        "Store.Put": ("method", 6, 6),
    }


def test_go_function_variables() -> None:
    source = """\
package main

var handler = func(id int) int {
	return id
}

var (
	limit        = 3
	open, closed = func() {}, func() {}
)
"""
    assert spans(source, "main.go") == {
        "handler": ("function", 3, 5),
        "open": ("function", 9, 9),
        "closed": ("function", 9, 9),
    }


def test_go_named_closures_belong_to_the_enclosing_function() -> None:
    source = """\
package main

func (s *Server) Start() {
	retry, limit := func() {
		wait := func() {}
		wait()
	}, 3
	go func() {
		stop := func() {}
		stop()
	}()
	retry()
}
"""
    assert spans(source, "main.go") == {
        "Server.Start": ("method", 3, 13),
        "Server.Start.retry": ("function", 4, 7),
        "Server.Start.retry.wait": ("function", 5, 5),
        "Server.Start.stop": ("function", 9, 9),
    }


def test_go_blank_identifier_is_not_a_symbol() -> None:
    source = """\
package main

var _ = func() {}

func _() {}

func setup() {
	_ = 1
}
"""
    assert set(spans(source, "main.go")) == {"setup"}
