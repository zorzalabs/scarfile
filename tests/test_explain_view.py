"""What `scarfile explain` prints, line by line."""

from __future__ import annotations

from textwrap import dedent

import pytest
from scar_helpers import NOW, scar

from scarfile.explain import (
    build_commit_report,
    build_report,
    fold_commit_report,
    fold_report,
    rules_that_apply,
)
from scarfile.explain_view import render_commit, render_report
from scarfile.store import CommitRecord, InvariantDetail, PinnedRule

SCARS = [
    scar("aaaaaaaa1", symbol="Cache.get", days_old=3, subject="fix: return a copy of the cached entry"),
    scar(
        "bbbbbbbb2",
        symbol="Cache.get",
        signal="revert",
        days_old=40,
        subject='Revert "perf: read the entry before taking the lock, which saves a few microseconds"',
    ),
    scar("bbbbbbbb2", symbol="Cache.get", signal="hotspot", days_old=40, subject="3 commits"),
    scar(
        "cccccccc3",
        symbol="Cache.put",
        signal="race_condition",
        days_old=400,
        subject="Hold the lock while the entry is written",
    ),
    scar("dddddddd4", days_old=900, subject="fix: missing import"),
]
RULES = [
    PinnedRule("38fc51cdac8e", "app.py::Cache.get", "app.py", "Hold the lock across the whole read.", ""),
    PinnedRule(
        "0123456789ab",
        "",
        "app.py",
        "This file is imported by the installer, so it must not depend on third-party packages.",
        "",
    ),
]


def render(
    scars: list[InvariantDetail], rules: list[PinnedRule] | None = None, **options: object
) -> str:
    report = build_report("app.py", scars, rules or [], now=NOW)
    return render_report(report, **{"width": 80, **options}).plain


def layout(text: str) -> str:
    return dedent(text).strip("\n")


def test_summary_then_rules_then_scars_by_symbol() -> None:
    assert render(SCARS, RULES) == layout("""
        app.py: high risk
        Broke 4 times, last on 2026-12-23: 1 race condition, 1 revert, 2 bugfixes.
        2 pinned rules to keep.

        Pinned rules
          38fc51cdac8e  Cache.get: Hold the lock across the whole read.
          0123456789ab  Whole file: This file is imported by the installer, so it must
                        not depend on third-party packages.

        Cache.get  hotspot, 1 revert, 1 bugfix, last 2026-12-23
          bbbbbbbb  2026-11-16  revert  Revert "perf: read the entry before taking the
                                        lock, which saves a few microseconds"
          aaaaaaaa  2026-12-23  bugfix  fix: return a copy of the cached entry

        Cache.put  1 race condition, last 2025-11-21
          cccccccc  2025-11-21  race condition  Hold the lock while the entry is written

        Whole file  1 bugfix, last 2024-07-09
          dddddddd  2024-07-09  fix: missing import
    """)


def test_one_old_fix() -> None:
    assert render(SCARS[-1:]) == layout("""
        app.py: low risk
        Broke once, on 2024-07-09: 1 bugfix.

        Whole file  1 bugfix, last 2024-07-09
          dddddddd  2024-07-09  fix: missing import
    """)


def test_a_rule_without_any_scars() -> None:
    assert render([], RULES[:1]) == layout("""
        app.py
        Nothing broke here in the history that was scanned.
        1 pinned rule to keep.

        Pinned rules
          38fc51cdac8e  Cache.get: Hold the lock across the whole read.
    """)


def test_scores_go_below_each_scar() -> None:
    assert render(SCARS[-1:], scores=True).splitlines()[-2:] == [
        "  dddddddd  2024-07-09  fix: missing import",
        "                        0.043 = severity 0.30 × confidence 0.80 × age 0.18",
    ]


@pytest.mark.parametrize("width", [40, 60, 80, 120])
def test_nothing_is_wider_than_the_terminal(width: int) -> None:
    assert max(map(len, render(SCARS, RULES, width=width, scores=True).splitlines())) <= width


def test_a_commit_that_broke_two_symbols_counts_once() -> None:
    twice = [scar("aaaaaaaa1", symbol="load"), scar("aaaaaaaa1", symbol="save")]

    assert "Broke once" in render(twice)


def many_scars(places: int, scars_each: int) -> list[InvariantDetail]:
    return [
        scar(f"{place}{number}", symbol=f"f{place}", days_old=10 * place + number)
        for place in range(places)
        for number in range(scars_each)
    ]


def render_folded(scars: list[InvariantDetail], limit: int | None = None) -> str:
    report = build_report("app.py", scars, [], now=NOW)
    return render_report(fold_report(report, limit=limit), width=80).plain


def test_places_and_scars_that_matter_less_are_folded() -> None:
    output = render_folded(many_scars(places=8, scars_each=4))

    assert output.count("\n  and 2 more") == 5
    assert output.endswith("\n\n3 more places with 12 scars. Add --all to see everything.")
    # The summary still counts everything.
    assert "Broke 32 times" in output


def test_limit_sets_the_number_of_places() -> None:
    output = render_folded(many_scars(places=3, scars_each=1), limit=2)

    assert "f1  1 bugfix" in output
    assert "f2  1 bugfix" not in output
    assert output.endswith("1 more place with 1 scar. Add --all to see everything.")


def test_a_single_place_shows_more_scars() -> None:
    scars = many_scars(places=1, scars_each=12)

    assert render_folded(scars).endswith("  and 2 more\n\nAdd --all to see everything.")
    assert "  and 9 more" in render_folded(scars, limit=3)


def test_nothing_is_said_about_folding_when_everything_is_shown() -> None:
    assert "more" not in render_folded(many_scars(places=5, scars_each=2))


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        (None, ["file", "class", "method", "other"]),
        ("Cache.get", ["file", "class", "method"]),
        ("app.py::Cache.get", ["file", "class", "method"]),
        ("Cache", ["file", "class", "method", "other"]),
        ("load", ["file"]),
    ],
)
def test_a_symbol_gets_the_rules_check_would_apply(symbol: str | None, expected: list[str]) -> None:
    targets = {"file": "", "class": "Cache", "method": "Cache.get", "other": "Cache.put"}
    rules = [
        PinnedRule(name, f"app.py::{target}" if target else "", "app.py", "Keep it.", "")
        for name, target in targets.items()
    ]

    assert [rule.id for rule in rules_that_apply(rules, "app.py", symbol)] == expected


COMMIT = CommitRecord(
    "bbbbbbbb2",
    "Ada",
    "ada@example.com",
    "2026-11-16T00:00:00+00:00",
    'Revert "perf: read the entry before taking the lock, which saves a few microseconds"',
    "This reverts commit 0123abc.\n\nTwo requests could see a half-written entry, and the second one crashed.",
)


def test_a_commit() -> None:
    assert render_commit(build_commit_report(COMMIT, SCARS, now=NOW), width=80).plain == layout("""
        bbbbbbbb  Revert "perf: read the entry before taking the lock, which saves a few
                  microseconds"
        2026-11-16 by Ada, revert

          This reverts commit 0123abc.

          Two requests could see a half-written entry, and the second one crashed.

        Scars
          app.py::Cache.get

        Add --diff to see what changed.
    """)


def test_a_commit_with_many_scars_is_folded() -> None:
    scars = [scar("bbbbbbbb2", symbol=f"f{number}") for number in range(15)]
    report = fold_commit_report(build_commit_report(COMMIT, scars, now=NOW))

    assert "\n  and 5 more. Add --all to see them." in render_commit(report).plain
