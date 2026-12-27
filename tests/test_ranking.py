"""The order scars are shown in."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from scarfile.ranking import (
    RankedScar,
    is_support_file,
    is_test_file,
    rank_scars,
    rank_spots,
)
from scarfile.store import InvariantDetail, InvariantRecord

NOW = datetime(2026, 12, 26, tzinfo=UTC)


def scar(
    name: str,
    *,
    signal: str = "bugfix",
    days_old: float = 0,
    confidence: float = 0.8,
    file_path: str = "app.py",
    symbol: str = "",
    date: str | None = None,
    spread: int = 1,
) -> InvariantDetail:
    """Build a scar whose commit hash is `name`."""
    if date is None:
        date = (NOW - timedelta(days=days_old)).isoformat()
    return InvariantDetail(
        invariant=InvariantRecord(
            file_path=file_path,
            commit_hash=name,
            signal_type=signal,
            confidence=confidence,
            summary=name,
            symbol_id=f"{file_path}::{symbol}" if symbol else "",
            created_at=date,
        ),
        commit_subject=name,
        author_name="Test Author",
        authored_at=date,
        commit_spread=spread,
    )


def names(ranked: list[RankedScar]) -> list[str]:
    return [item.detail.invariant.commit_hash for item in ranked]


def test_a_serious_scar_ranks_above_a_plain_bugfix() -> None:
    ranked = rank_scars([scar("fix"), scar("workaround", signal="workaround"),
                         scar("revert", signal="revert")], now=NOW)

    assert names(ranked) == ["revert", "workaround", "fix"]


def test_last_weeks_fix_ranks_above_a_revert_from_five_years_ago() -> None:
    old_revert = scar("old", signal="revert", days_old=5 * 365, confidence=0.95)

    assert names(rank_scars([old_revert, scar("new", days_old=7)], now=NOW)) == ["new", "old"]


def test_last_years_revert_ranks_above_last_weeks_fix() -> None:
    revert = scar("revert", signal="revert", days_old=365, confidence=0.95)

    assert names(rank_scars([scar("fix", days_old=7), revert], now=NOW)) == ["revert", "fix"]


def test_a_scar_counts_half_after_one_half_life() -> None:
    today, year_old = rank_scars([scar("a"), scar("b", days_old=365)], now=NOW)
    assert year_old.score.total == pytest.approx(today.score.total / 2)

    _, month_old = rank_scars([scar("a"), scar("b", days_old=30)], now=NOW, half_life_days=30)
    assert month_old.score.recency == pytest.approx(0.5)


def test_a_date_in_the_future_counts_as_today() -> None:
    future, today = rank_scars([scar("today"), scar("future", days_old=-900)], now=NOW)

    assert names([future, today]) == ["future", "today"]
    assert future.score.total == today.score.total


@pytest.mark.parametrize("date", ["", "not a date"])
def test_a_scar_without_a_usable_date_comes_last(date: str) -> None:
    broken = scar("broken", signal="revert", date=date)

    assert names(rank_scars([broken, scar("old", days_old=9000)], now=NOW)) == ["old", "broken"]


def test_a_symbol_that_broke_twice_ranks_above_one_that_broke_once() -> None:
    once = scar("once", symbol="load")
    twice = [scar("first", symbol="save", days_old=20), scar("second", symbol="save", days_old=10)]

    assert names(rank_scars([once, *twice], now=NOW)) == ["second", "first", "once"]


def test_a_revert_of_the_same_symbol_counts_more_than_another_fix() -> None:
    fixes = [scar("a", symbol="load"), scar("b", symbol="load")]
    reverted = [scar("c", symbol="save"), scar("d", symbol="save", signal="revert")]
    scores = {
        item.detail.commit_subject: item.score.repeats
        for item in rank_scars([*fixes, *reverted], now=NOW)
    }

    assert scores["c"] > scores["a"] == 1.25


def test_a_revert_stays_above_the_other_scars_of_its_symbol() -> None:
    race = scar("race", symbol="load", signal="race_condition", confidence=0.94)
    revert = scar("revert", symbol="load", signal="revert", confidence=0.95)
    ranked = rank_scars([race, revert], now=NOW)

    assert names(ranked) == ["revert", "race"]
    assert ranked[0].score.repeats == ranked[1].score.repeats > 1.25


def test_one_commit_listed_twice_is_not_a_repeat() -> None:
    ranked = rank_scars([scar("a", symbol="load"), scar("a", symbol="load", signal="hotspot")], now=NOW)

    assert {item.score.repeats for item in ranked} == {1.0}


@pytest.mark.parametrize(
    "path",
    ["tests/regression.rs", "context_test.go", "pkg/test_basic.py", "tests/conftest.py",
     "src/__tests__/a.ts", "ui/button.test.tsx", "ui/button.spec.js", "src/test/java/A.java"],
)
def test_test_files_are_recognised(path: str) -> None:
    assert is_test_file(path)


@pytest.mark.parametrize(
    "path", ["src/testimony.py", "contest.go", "latest.py", "src/attestation/a.ts", "test", "spec.md"]
)
def test_other_files_are_not_test_files(path: str) -> None:
    assert not is_test_file(path)


@pytest.mark.parametrize(
    "path", ["docs/config.rst", "README.md", ".github/workflows/ci.yml", ".travis.yml", "Makefile"]
)
def test_docs_and_ci_are_support_files(path: str) -> None:
    assert is_support_file(path)
    assert not is_test_file(path)


@pytest.mark.parametrize("path", ["src/docs.py", "Cargo.toml", "docs/conf.py", "requirements.txt"])
def test_other_files_are_not_support_files(path: str) -> None:
    assert not is_support_file(path)


@pytest.mark.parametrize("path", ["tests/test_app.py", "docs/api.md", ".github/workflows/ci.yml"])
def test_a_support_file_ranks_below_the_code(path: str) -> None:
    support = scar("support", file_path=path)

    assert names(rank_scars([support, scar("code", days_old=300)], now=NOW)) == ["code", "support"]


def test_a_commit_that_sweeps_the_codebase_ranks_below_a_focused_one() -> None:
    sweep, small = scar("sweep", spread=221), scar("small", spread=5, days_old=300)
    ranked = rank_scars([sweep, small], now=NOW)

    assert names(ranked) == ["small", "sweep"]
    assert ranked[0].score.focus == 1.0


def test_breakdown_names_the_factors_that_matter() -> None:
    plain, wide = rank_scars(
        [scar("plain"), scar("wide", file_path="docs/a.md", spread=20, days_old=365)], now=NOW
    )

    assert plain.score.breakdown == "0.240 = severity 0.30 × confidence 0.80"
    assert wide.score.breakdown == (
        "0.015 = severity 0.30 × confidence 0.80 × age 0.50 × support file 0.25 × wide commit 0.50"
    )


def random_scars(rng: random.Random) -> list[InvariantDetail]:
    return [
        scar(
            f"{number:03}",
            signal=rng.choice(["revert", "regression", "hotfix", "workaround", "bugfix", "hotspot"]),
            days_old=rng.choice([0, 1, 30, 365, 4000, 20000]),
            confidence=rng.choice([0.5, 0.75, 0.8, 0.95]),
            file_path=rng.choice(["app.py", "db.py", "tests/test_app.py"]),
            symbol=rng.choice(["", "load", "save"]),
            spread=rng.choice([1, 4, 20, 300]),
        )
        for number in range(rng.randint(2, 25))
    ]


@pytest.mark.parametrize("seed", range(50))
def test_order_does_not_depend_on_the_input_order_or_on_the_day(seed: int) -> None:
    rng = random.Random(seed)
    scars = random_scars(rng)
    expected = names(rank_scars(scars, now=NOW))

    rng.shuffle(scars)

    assert names(rank_scars(scars, now=NOW)) == expected
    assert names(rank_scars(scars, now=NOW + timedelta(days=200))) == expected


@pytest.mark.parametrize("half_life", [1, 365, 10_000])
@pytest.mark.parametrize("seed", range(50))
def test_newer_never_ranks_below_older_when_all_else_is_equal(seed: int, half_life: float) -> None:
    rng = random.Random(seed)
    scars = random_scars(rng)
    older = rng.choice(scars)
    date = (datetime.fromisoformat(older.authored_at) + timedelta(days=rng.randint(1, 9))).isoformat()
    newer = replace(
        older, invariant=replace(older.invariant, commit_hash="newer"), authored_at=date
    )

    order = names(rank_scars([*scars, newer], now=NOW, half_life_days=half_life))

    assert order.index("newer") < order.index(older.invariant.commit_hash)


def test_the_function_that_breaks_most_is_the_most_fragile_spot() -> None:
    save = [scar(f"save{number}", symbol="save", days_old=10 * number) for number in range(4)]
    spots = rank_spots([scar("load", symbol="load"), *save, scar("file")], now=NOW)

    assert [spot.name for spot in spots] == ["app.py::save", "app.py", "app.py::load"]
    assert spots[0].score > spots[1].score


def test_a_commit_counts_once_per_file() -> None:
    wide = [scar("wide", symbol=name) for name in ("a", "b", "c")]
    twice = [scar("one", file_path="db.py"), scar("two", file_path="db.py")]
    hotspot = scar("wide", signal="hotspot")

    spots = rank_spots([*wide, *twice, hotspot], by_file=True, now=NOW)

    assert [(spot.name, len(spot.scars)) for spot in spots] == [("db.py", 2), ("app.py", 1)]


def test_a_spot_says_what_happened_and_when_last() -> None:
    scars = [
        scar("a", days_old=5),
        scar("b", signal="revert", days_old=90),
        scar("c", signal="race_condition", days_old=40),
        scar("d", days_old=70),
    ]
    (spot,) = rank_spots(scars, now=NOW)

    assert spot.reason == "1 race condition, 1 revert, 2 bugfixes"
    assert spot.last_date == "2026-12-21"


@pytest.mark.parametrize("by_file", [False, True])
@pytest.mark.parametrize("seed", range(50))
def test_order_of_spots_is_stable(seed: int, by_file: bool) -> None:
    rng = random.Random(seed)
    scars = random_scars(rng)
    expected = [spot.name for spot in rank_spots(scars, by_file=by_file, now=NOW)]

    rng.shuffle(scars)

    for later in (NOW, NOW + timedelta(days=200), NOW + timedelta(days=90_000)):
        assert [spot.name for spot in rank_spots(scars, by_file=by_file, now=later)] == expected


@pytest.mark.parametrize(
    ("scars", "risk"),
    [
        ([scar("fix")], "low"),
        ([scar("a"), scar("b", days_old=30)], "medium"),
        ([scar(name, days_old=10) for name in "abcd"], "high"),
        ([scar("revert", signal="revert", confidence=0.95)], "high"),
        ([scar("revert", signal="revert", confidence=0.95, days_old=365)], "medium"),
        ([scar("revert", signal="revert", confidence=0.95, days_old=5 * 365)], "low"),
        ([scar("revert", signal="revert", confidence=0.95, file_path="tests/test_app.py")], "low"),
    ],
)
def test_risk_depends_on_how_serious_how_many_and_how_recent(
    scars: list[InvariantDetail], risk: str
) -> None:
    (spot,) = rank_spots(scars, now=NOW)

    assert spot.risk == risk
