"""Measure commit classification against real, hand-labelled commits."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scarfile.git_miner import classify_commit_message, is_noise_commit

# 50 commits each from gin, Flask and ripgrep: 30 picked at random and 20 at random from subjects
# with words like "fix", "wrong" or "avoid". `scar` is true when the commit repairs, reverts or works
# around something broken in code, tests or CI. Text fixes, features and cleanups are false.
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
    assert len(correct) / len(found) >= 0.78, wrong
    assert len(correct) / len(labelled) >= 0.97, missed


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
