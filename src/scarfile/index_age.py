"""Compare the index with the history."""

from __future__ import annotations

from pathlib import Path

from scarfile.git_miner import count_commits_since
from scarfile.store import ScarStore


def describe_index_age(repo_root: Path, store: ScarStore, *, head: str = "HEAD") -> str | None:
    """Say which commits up to `head` the index doesn't know, or return None if it knows them all."""
    behind = count_commits_since(
        repo_root, lambda commit_hash: store.get_commit(commit_hash) is not None, head=head
    )
    if behind == 0:
        return None
    if behind is None:
        return "none of the latest commits are in it"
    return f"it's {behind} commit{'' if behind == 1 else 's'} behind"
