"""Output works on consoles that can't show every character, such as older Windows ones."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from git_helpers import commit_file, init_repo


def _scarfile(*args: str, encoding: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-c", "from scarfile import main; main()", *args],
        capture_output=True,
        env={**os.environ, "PYTHONIOENCODING": encoding, "PYTHONUTF8": "0"},
        check=False,
    )


@pytest.mark.parametrize("encoding", ["ascii", "cp1252"])
def test_characters_the_console_lacks_do_not_crash(tmp_path: Path, encoding: str) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", "x = 1\n", "fix: crash on 日本語 input")

    scan = _scarfile("scan", str(repo), encoding=encoding)
    explain = _scarfile("explain", "app.py", "--repo", str(repo), encoding=encoding)

    assert scan.returncode == 0, scan.stderr
    assert explain.returncode == 0, explain.stderr
    assert b"fix: crash on" in explain.stdout


def test_utf8_consoles_show_every_character(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    commit_file(repo, "app.py", "x = 1\n", "fix: crash on 日本語 input")
    _scarfile("scan", str(repo), encoding="utf-8")

    explain = _scarfile("explain", "app.py", "--repo", str(repo), encoding="utf-8")

    assert "日本語" in explain.stdout.decode("utf-8")
