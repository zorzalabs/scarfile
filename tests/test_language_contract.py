"""What every supported language has to get right. A new language only needs a sample here."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo
from symbol_helpers import spans
from typer.testing import CliRunner

from scarfile.ast_anchor import extract_symbols
from scarfile.cli import app
from scarfile.languages import LANGUAGES
from scarfile.store import DEFAULT_DB_RELATIVE_PATH, ScarStore


@dataclass(frozen=True)
class Sample:
    """A type `Cache` with a method `get` that returns `OLD`, and a function or method `stop` after it."""

    source: str
    get: str = "Cache.get"
    stop: str = "stop"


_JAVASCRIPT = """\
class Cache {
  get(key) {
    return OLD;
  }
}

function stop() {
  return 1;
}
"""

SAMPLES: dict[str, Sample] = {
    "python": Sample(
        """\
class Cache:
    def get(self, key):
        return OLD


def stop():
    return 1
"""
    ),
    "typescript": Sample(_JAVASCRIPT.replace("key", "key: string")),
    "tsx": Sample(_JAVASCRIPT),
    "go": Sample(
        """\
package cache

type Cache struct{}

func (c *Cache) get(key string) string {
	return OLD
}

func stop() int {
	return 1
}
"""
    ),
    "rust": Sample(
        """\
struct Cache;

impl Cache {
    fn get(&self, key: &str) -> u8 {
        OLD
    }
}

fn stop() -> u8 {
    1
}
"""
    ),
    "java": Sample(
        """\
class Cache {
    String get(String key) {
        return OLD;
    }
}

class Main {
    int stop() {
        return 1;
    }
}
""",
        stop="Main.stop",
    ),
}

every_language = pytest.mark.parametrize("key", [spec.key for spec in LANGUAGES])
_EXTENSIONS = {spec.key: sorted(spec.extensions) for spec in LANGUAGES}


def _file(key: str) -> str:
    return f"src/cache{_EXTENSIONS[key][0]}"


def test_every_language_has_a_sample() -> None:
    assert set(SAMPLES) == set(_EXTENSIONS)


@every_language
def test_types_methods_and_functions_have_symbols(key: str) -> None:
    sample = SAMPLES[key]
    assert {"Cache", sample.get, sample.stop} <= set(spans(sample.source, _file(key)))


@every_language
def test_symbols_are_well_formed(key: str) -> None:
    source = SAMPLES[key].source
    symbols = extract_symbols(source, _file(key))
    for symbol in symbols:
        assert symbol.symbol_id == f"{_file(key)}::{symbol.qualname}"
        assert symbol.qualname.split(".")[-1] == symbol.name
        assert 1 <= symbol.start_line <= symbol.end_line <= source.count("\n")
    # Other code relies on outer symbols coming before inner ones.
    starts = [symbol.start_line for symbol in symbols]
    assert starts == sorted(starts)


@every_language
def test_line_endings_and_other_alphabets_do_not_move_symbols(key: str) -> None:
    source = SAMPLES[key].source
    expected = spans(source, _file(key))
    assert spans(source.replace("\n", "\r\n"), _file(key)) == expected
    assert spans(source.replace("OLD", '"zażółć 🦀"'), _file(key)) == expected


@every_language
def test_a_syntax_error_at_the_end_keeps_what_comes_before(key: str) -> None:
    sample = SAMPLES[key]
    intact = spans(sample.source, _file(key))
    broken = spans(sample.source + "\n)) = (\n", _file(key))
    assert broken[sample.get] == intact[sample.get]
    assert broken[sample.stop] == intact[sample.stop]


@every_language
def test_scan_anchors_a_fix_to_the_method(key: str, tmp_path: Path) -> None:
    sample = SAMPLES[key]
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, _file(key), sample.source, "feat: add cache")
    commit_file(repo, _file(key), sample.source.replace("OLD", "NEW"), "fix: crash on a missing key")
    result = CliRunner().invoke(app, ["scan", str(repo)])
    assert result.exit_code == 0, result.output

    with ScarStore(repo / DEFAULT_DB_RELATIVE_PATH) as store:
        scars = store.get_invariants_for_file(_file(key))
    assert [scar.invariant.symbol_id for scar in scars] == [f"{_file(key)}::{sample.get}"]


@every_language
def test_the_readme_lists_every_extension(key: str) -> None:
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    for extension in _EXTENSIONS[key]:
        assert f"`{extension}`" in readme
