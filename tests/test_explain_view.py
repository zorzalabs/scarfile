"""What `scarfile explain` prints, line by line."""

from __future__ import annotations

from textwrap import dedent

import pytest
from scar_helpers import NOW, scar

from scarfile.explain import build_report
from scarfile.explain_view import render_report
from scarfile.store import InvariantDetail, PinnedRule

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
