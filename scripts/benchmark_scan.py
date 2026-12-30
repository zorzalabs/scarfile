"""Time a first and a second `scarfile scan` of a repository, each into a fresh index.

    uv run python scripts/benchmark_scan.py ~/code/gin --max-commits 600

The repository isn't changed: the index goes to a temporary directory.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def time_scan(repo: Path, db: Path, extra: list[str]) -> float:
    """Return how many seconds one scan takes, with the start of Python included."""
    command = [sys.executable, "-c", "from scarfile.cli import main; main()", "scan"]
    start = time.perf_counter()
    subprocess.run([*command, str(repo), "--db", str(db), *extra], check=True, capture_output=True)
    return time.perf_counter() - start


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", type=Path)
    parser.add_argument("--max-commits", type=int)
    parser.add_argument("--runs", type=int, default=1, help="Repeat, and show the fastest.")
    args = parser.parse_args()

    extra = [] if args.max_commits is None else ["--max-commits", str(args.max_commits)]
    first: list[float] = []
    second: list[float] = []
    for _ in range(args.runs):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "scarfile.db"
            first.append(time_scan(args.repo, db, extra))
            second.append(time_scan(args.repo, db, extra))
    print(f"first scan:  {min(first):6.2f} s")
    print(f"second scan: {min(second):6.2f} s")


if __name__ == "__main__":
    main()
