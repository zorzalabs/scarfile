"""Helpers for building temporary git repositories in tests."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def git(repo: Path, *args: str, env_extra: dict[str, str] | None = None) -> str:
    """Run git in `repo` with a fixed identity and return its stripped stdout."""
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test Author",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test Author",
            "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
    )
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=True,
    )
    return proc.stdout.strip()


def init_repo(path: Path) -> Path:
    """Create an empty repository on `main`."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-b", "main")
    git(path, "config", "user.name", "Test Author")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "commit.gpgsign", "false")
    return path


def commit_file(
    repo: Path,
    rel_path: str,
    content: str,
    message: str,
    *,
    body: str | None = None,
) -> str:
    """Write one file, commit it, and return the commit hash."""
    return commit_files(repo, {rel_path: content}, message, body=body)


def commit_files(
    repo: Path,
    files: dict[str, str],
    message: str,
    *,
    body: str | None = None,
    env_extra: dict[str, str] | None = None,
) -> str:
    """Write several files, commit them together, and return the commit hash."""
    for rel_path, content in files.items():
        target = repo / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    git(repo, "add", "--force", "--", *files)
    cmd = ["commit", "-m", message]
    if body:
        cmd.extend(["-m", body])
    git(repo, *cmd, env_extra=env_extra)
    return git(repo, "rev-parse", "HEAD")
