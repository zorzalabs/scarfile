"""Long-running git processes that answer many questions, instead of one process per question."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType
from typing import IO, Self


class GitBatch:
    """Reads files and diffs from a repository through one git process for each.

    A process starts with the first question and stops at the end of the `with` block. If git gives up
    on a damaged object, that question has no answer, and the next one starts a new process.
    """

    def __init__(self, repo_root: Path) -> None:
        self._repo_root = repo_root
        self._blobs: subprocess.Popen[bytes] | None = None
        self._diffs: subprocess.Popen[bytes] | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Stop the git processes."""
        for process in (self._blobs, self._diffs):
            if process is not None:
                _stop(process)
        self._blobs = self._diffs = None

    def read_file(self, commit_hash: str, file_path: str) -> bytes | None:
        """Return a file as it was in a commit, or None if the commit doesn't have it."""
        name = f"{commit_hash}:{file_path}"
        if "\n" in name:
            # Questions are separated by line breaks, so this one can't be asked here.
            result = subprocess.run(
                ["git", "-C", str(self._repo_root), "cat-file", "blob", name],
                capture_output=True,
                check=False,
            )
            return result.stdout if result.returncode == 0 else None

        if self._blobs is None:
            self._blobs = self._start(["cat-file", "--batch"])
        _ask(self._blobs, name)
        output = _stdout(self._blobs)
        # "<hash> <type> <size>", or for example "<name> missing", where the name can have spaces.
        answer = output.readline()
        if not answer:
            _stop(self._blobs)
            self._blobs = None
        header = answer.rstrip(b"\n").split(b" ")
        if len(header) != 3 or not header[2].isdigit():
            return None
        content = output.read(int(header[2]))
        output.read(1)
        return content if header[1] == b"blob" else None

    def read_diff(self, commit_hash: str, options: Sequence[str]) -> bytes:
        """Return what a commit changed. A merge is compared with its first parent.

        The options have to be the same for every question, because the process keeps the first ones.
        """
        if self._diffs is None:
            self._diffs = self._start(
                ["diff-tree", "--stdin", "-r", "-p", "--root", "--diff-merges=first-parent"]
                + ["--format=", *options]
            )
        # git repeats a line that isn't a commit, which shows where the diff ends. No line of a diff
        # can look like it: they start with a sign, a space or one of git's own keywords.
        end = f"end of {commit_hash}"
        _ask(self._diffs, f"{commit_hash}\n{end}")
        lines: list[bytes] = []
        for line in _stdout(self._diffs):
            if line.rstrip(b"\n") == end.encode():
                return b"".join(lines)
            lines.append(line)
        _stop(self._diffs)
        self._diffs = None
        return b""

    def _start(self, args: list[str]) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            ["git", "-C", str(self._repo_root), *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )


def _stdout(process: subprocess.Popen[bytes]) -> IO[bytes]:
    assert process.stdout is not None
    return process.stdout


def _ask(process: subprocess.Popen[bytes], question: str) -> None:
    assert process.stdin is not None
    process.stdin.write(question.encode("utf-8", errors="surrogateescape") + b"\n")
    process.stdin.flush()


def _stop(process: subprocess.Popen[bytes]) -> None:
    # Closing its input ends the process. Its output is closed too, or it could wait for a reader.
    for stream in (process.stdin, process.stdout):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
    process.wait()
