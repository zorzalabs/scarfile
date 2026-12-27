"""Measure commit classification against real, hand-labelled commits."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scarfile.git_miner import classify_commit_message, is_noise_commit

# 50 commits each from gin, Flask and ripgrep: 30 picked at random and 20 at random from subjects
# with words like "fix", "wrong" or "avoid". `scar` is true when the commit repairs, reverts or works
# around something broken in code, tests or CI. Text and typing fixes, features and cleanups are false.
LABELLED_COMMITS = Path(__file__).parent / "data" / "commit_messages.json"


def _is_scar(commit: dict) -> bool:
    classification = classify_commit_message(commit["subject"], commit["body"])
    return classification.primary_signal is not None and not is_noise_commit(
        commit["subject"], commit["body"], commit["files"], classification
    )


def test_precision_and_recall_on_real_commits() -> None:
    commits = json.loads(LABELLED_COMMITS.read_text(encoding="utf-8"))
    assert len(commits) == 150

    found = [commit for commit in commits if _is_scar(commit)]
    correct = [commit for commit in found if commit["scar"]]
    labelled = [commit for commit in commits if commit["scar"]]

    wrong = [commit["subject"] for commit in found if not commit["scar"]]
    missed = [commit["subject"] for commit in labelled if commit not in found]
    assert len(correct) / len(found) >= 0.89, wrong
    assert len(correct) / len(labelled) >= 0.91, missed


@pytest.mark.parametrize(
    ("subject", "reference"),
    [
        ("feat: add trusted proxies (#2632)", "#2632"),
        ("Adjust retry backoff per PROJ-108", "PROJ-108"),
    ],
)
def test_issue_number_alone_is_not_a_scar(subject: str, reference: str) -> None:
    classification = classify_commit_message(subject)

    assert classification.primary_signal is None
    assert classification.matched_signals == ()
    assert classification.issue_refs == (reference,)


def test_issue_number_does_not_raise_confidence() -> None:
    plain = classify_commit_message("fix: reject blank tokens")
    numbered = classify_commit_message("fix: reject blank tokens (#42)")

    assert numbered.confidence == plain.confidence
    assert numbered.matched_signals == ("bugfix",)
    assert numbered.issue_refs == ("#42",)


def test_keyword_only_in_the_body_scores_lower() -> None:
    in_subject = classify_commit_message("Resolve deadlock in the worker pool")
    in_body = classify_commit_message("Rework the worker pool", "The old one could deadlock.")

    assert in_subject.primary_signal == in_body.primary_signal == "race_condition"
    assert in_body.confidence < in_subject.confidence


def test_subject_decides_the_signal_before_the_body() -> None:
    classification = classify_commit_message(
        "fix: reject blank tokens", "Not related to the race condition in the pool."
    )

    assert classification.primary_signal == "bugfix"
    assert classification.confidence == 0.80
    assert classification.matched_signals == ("bugfix", "race_condition")


def test_revert_named_only_in_the_body_keeps_its_score() -> None:
    classification = classify_commit_message(
        "Go back to the old cache", "This reverts commit 0aaf232b1c."
    )

    assert classification.primary_signal == "revert"
    assert classification.confidence == 0.95


@pytest.mark.parametrize("body", ["Fixes #964", "fix gh-12, fixes #13", "Fixes: PROJ-7"])
def test_closing_an_issue_in_the_body_is_not_a_fix(body: str) -> None:
    assert classify_commit_message("ripgrep: add --no-pre flag", body).matched_signals == ()


def test_closing_a_full_issue_link_in_the_body_is_not_a_fix() -> None:
    body = "Fix https://github.com/gin-gonic/gin/issues/1768"

    assert classify_commit_message("Make the color methods public", body).matched_signals == ()


@pytest.mark.parametrize("prefix", ["chore", "chore(lint)", "ci", "build", "test", "tests"])
def test_housekeeping_needs_a_keyword_in_the_subject(prefix: str) -> None:
    body = "Turns on the check for race conditions."

    assert classify_commit_message(f"{prefix}: tighten the rules", body).primary_signal is None
    assert classify_commit_message(f"{prefix}: fix the rules", body).primary_signal == "bugfix"


def test_housekeeping_revert_is_found_in_the_body() -> None:
    classification = classify_commit_message("ci: old runner", "This reverts commit 0aaf232b1c.")

    assert classification.primary_signal == "revert"


def test_pinned_dependency_keeps_the_reason_from_its_body() -> None:
    classification = classify_commit_message(
        "deps: pin to atty 0.2.6", "atty 0.2.7 contains a regression in cygwin terminals."
    )

    assert classification.primary_signal == "regression"


@pytest.mark.parametrize(
    "subject",
    ["ripgrep: add --fixed-strings flag", "Use fixed-size buffers", "Merge branch 'fix-header'"],
)
def test_fix_as_part_of_a_name_is_not_a_bugfix(subject: str) -> None:
    assert classify_commit_message(subject).matched_signals == ()


def test_removing_a_workaround_is_not_a_workaround() -> None:
    removed = classify_commit_message("Remove the CRLF hack", "This hack is no longer needed.")
    replaced = classify_commit_message("fix: drop the hack that broke CRLF files")

    assert removed.matched_signals == ()
    assert replaced.matched_signals == ("regression", "bugfix")


def _is_scar_in_code(subject: str, body: str = "") -> bool:
    return _is_scar({"subject": subject, "body": body, "files": ["src/app.py"]})


@pytest.mark.parametrize(
    "subject",
    [
        "fix example",
        "fix comment",
        "Fixes example code",
        "fix: update autotls example. (#965)",
        "Fixed a comment",
        "fix comment in `mode.go` (#2129)",
        "chore: fix some function names in comment (#4131)",
        "Fix a syntax error in a code comment (#3201)",
        "Fixed documentation error",
        "fix docs ref",
        "Small doc fix on Context's ClientIP() method. (#3180)",
        "Fixed error in errorhandler doc string. (#2014)",
        "helpers.py: Fix docs of url_for(..., _external=True)",
        "Fix broken func directives in docstrings",
        "printer: fix a few issues in the hyperlink docs",
        'chore: fix "a I/O" -> "an I/O" in Sink::Error docs (#3552)',
    ],
)
def test_fixing_text_is_not_a_scar(subject: str) -> None:
    assert not _is_scar_in_code(subject)


def test_fixing_a_typo_is_not_a_scar_whatever_the_body_mentions() -> None:
    assert not _is_scar_in_code("Fix typo in docs", "Also explain when the exception is raised.")


@pytest.mark.parametrize(
    "subject",
    [
        "fix docs build",
        "fix comment parser",
        "Fix parsing of comments",
        "fix: keep comments in the config file",
        "Fix pagination in comments",
        "fix js example test",
        "Fix crash in the example server",
        "Fix comment and release the lock twice",
        "fix: don't report ignored broken symlinks when following links (#2552)",
        'Revert "Fix comment"',
    ],
)
def test_fixing_code_that_mentions_text_is_still_a_scar(subject: str) -> None:
    assert _is_scar_in_code(subject)


@pytest.mark.parametrize("prefix", ["doc", "docs(api)", "readme", "fix(docs)", "chore(readme.md)"])
def test_docs_type_or_scope_is_not_a_scar(prefix: str) -> None:
    assert not _is_scar_in_code(f"{prefix}: fix newline escape")
    assert _is_scar_in_code(f'{prefix}: Revert "new layout"')


def test_other_scopes_are_still_scars() -> None:
    assert _is_scar_in_code("fix(docserver): escape newlines")


@pytest.mark.parametrize(
    "subject",
    [
        # All from Flask.
        "fix typing",
        "fix mypy finding",
        "fix mypy findings",
        "fix mypy finding with new werkzeug endpoint type",
        "fix pyright type errors",
        "fix jinja_loader annotation",
        "fix annotation for select_jinja_autoescape (#5808)",
        "fix type hint for `cli_runner.invoke`",
        "type hint fix for flask.send_file",
        "Fix typing on `app.session_interface`",
        "Fix typing of jinja decorators (#4109)",
        "Fix type annotation for `before_request` and `before_app_request` decorators",
        "fix: missing type annotations",
    ],
)
def test_fixing_types_for_the_type_checker_is_not_a_scar(subject: str) -> None:
    assert not _is_scar_in_code(subject)


@pytest.mark.parametrize(
    "subject",
    [
        # From Flask and gin. The first one broke the import on Python 3.6.0.
        "fix typing that wasn't available in Python 3.6.0",
        "Fix typing import issues",
        "fix data types in after_request test",
        "fix(binding): report the real type in the plain binding error (#5023)",
        "fix type annotation parser",
        "Fix resolving type hints",
        "fix lock order and type hints",
        "fix crash with type hints",
        'Revert "fix typing"',
    ],
)
def test_fixing_code_that_handles_types_is_still_a_scar(subject: str) -> None:
    assert _is_scar_in_code(subject)


def test_a_typing_fix_that_stops_a_crash_is_still_a_scar() -> None:
    assert _is_scar_in_code("fix typing", "The import crashed on Python 3.6.")


@pytest.mark.parametrize("subject", ["fix typing in the search box", "fix annotation for ingress"])
def test_typing_and_annotations_outside_python_are_still_scars(subject: str) -> None:
    assert _is_scar({"subject": subject, "body": "", "files": ["src/search.ts", "ingress.yaml"]})


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        # gin f8032c6e
        (
            "ci(test): make race jobs run the tests (#5022)",
            "- Use atomic coverage mode, since go test rejects count mode with -race",
        ),
        ("Add a race job for arm64", ""),
        ("Add a race detector workflow", ""),
        ("Run make test-race on every push", ""),
        ("Speed up the build", "The race job took ten minutes."),
    ],
)
def test_the_name_of_a_race_job_is_not_a_race_condition(subject: str, body: str) -> None:
    assert "race_condition" not in classify_commit_message(subject, body).matched_signals


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("fix: data race with trustedCIDRs (#2674) (#2675)", ""),
        ("test(gin): resolve race conditions in integration tests (#4453)", ""),
        ("Fix the race the race job found in Copy", ""),
        ("Fix data race found by make test-race", ""),
        ("Fix race condition in the job queue", ""),
        ("Lock the map in Copy", "The race job reports a data race here."),
    ],
)
def test_a_race_found_by_a_race_job_is_still_a_race_condition(subject: str, body: str) -> None:
    assert classify_commit_message(subject, body).primary_signal == "race_condition"
