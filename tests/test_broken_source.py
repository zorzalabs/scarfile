"""Symbols of files that don't parse completely."""

from __future__ import annotations

from pathlib import Path

from git_helpers import commit_file, git, init_repo
from symbol_helpers import spans
from typer.testing import CliRunner

from scarfile.ast_anchor import extract_symbols, map_line_ranges_to_symbols
from scarfile.checker import check_repository
from scarfile.cli import app

JAVA = """\
class Cache {
    void load() {
        if (empty) {
            fill();
        }
    }

    void save() {
        write();
    }

    static class Entry {
        void touch() {}
    }
}

class Other {
    void run() {}
}
"""


def test_an_error_in_one_function_leaves_the_others_alone() -> None:
    source = """\
def first():
    return 1


def broken():
    return (1 +


def last():
    return 3
"""
    assert spans(source, "a.py") == {
        "first": ("function", 1, 2),
        "broken": ("function", 5, 6),
        "last": ("function", 9, 10),
    }


def test_a_missing_brace_does_not_swallow_the_next_methods() -> None:
    broken = JAVA.replace("            fill();\n        }\n", "            fill();\n")

    # The parser no longer sees that `save` is a method, so its lines count for the class.
    assert spans(broken, "Cache.java") == {
        "Cache": ("class", 1, 14),
        "Cache.load": ("method", 2, 5),
        "Cache.Entry": ("class", 11, 13),
        "Cache.Entry.touch": ("method", 12, 12),
        "Other": ("class", 16, 18),
        "Other.run": ("method", 17, 17),
    }
    touched = map_line_ranges_to_symbols(extract_symbols(broken, "Cache.java"), [(8, 8)])
    assert [symbol.qualname for symbol in touched] == ["Cache"]


def test_a_broken_signature_keeps_its_name() -> None:
    assert spans("def broken(:\n    return 1\n", "a.py") == {"broken": ("function", 1, 2)}


def test_methods_that_lost_their_class_are_left_out() -> None:
    broken = JAVA.replace("class Cache {", "class Cache", 1)
    symbols = spans(broken, "Cache.java")

    assert "Other.run" in symbols
    assert not {"load", "save", "Entry", "Entry.touch"} & set(symbols)


def test_a_signature_over_several_lines_does_not_end_the_function() -> None:
    source = """\
fn copy<R>(
    from: R,
) -> Result<()>
where
    R: Read,
{
    let x = (1;
    done()
}

fn next() {}
"""
    assert spans(source, "a.rs") == {
        "copy": ("function", 1, 9),
        "next": ("function", 11, 11),
    }


def test_leftover_merge_conflict_markers() -> None:
    source = """\
package main

func first() {}

<<<<<<< HEAD
func second() { a() }
=======
func second() { b() }
>>>>>>> branch

func third() {}
"""
    assert {"first", "third"} <= set(spans(source, "main.go"))


def test_check_warns_about_a_function_while_it_does_not_parse(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    path = "src/Cache.java"
    commit_file(repo, path, JAVA, "feat: add cache")
    fixed = JAVA.replace("write();", "flush();\n        write();")
    fix = commit_file(repo, path, fixed, "fix: lost entries when saving")
    assert CliRunner().invoke(app, ["scan", str(repo)]).exit_code == 0

    (repo / path).write_text(fixed.replace("flush();", "flush(;"), encoding="utf-8")
    git(repo, "add", path)
    warnings = check_repository(repo, staged=True).warnings
    assert [(w.symbol_id, w.commit_hash) for w in warnings] == [(f"{path}::Cache.save", fix)]
