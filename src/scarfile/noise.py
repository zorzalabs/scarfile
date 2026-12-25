"""Recognise files and authors whose history says nothing about fragile code."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

_LOCK_FILE_NAMES: frozenset[str] = frozenset(
    {
        "bun.lockb",
        "go.mod",
        "go.sum",
        "gradle.lockfile",
        "npm-shrinkwrap.json",
        "package-lock.json",
        "package.resolved",
        "packages.lock.json",
        "pnpm-lock.yaml",
        ".terraform.lock.hcl",
    }
)
_CHANGELOG_STEMS: frozenset[str] = frozenset(
    {"changelog", "changes", "history", "news", "release-notes", "release_notes", "releasenotes"}
)
_TEXT_EXTENSIONS: frozenset[str] = frozenset({"", ".adoc", ".md", ".mdx", ".org", ".rst", ".txt"})
_VENDOR_DIRECTORIES: frozenset[str] = frozenset(
    {
        "bower_components",
        "godeps",
        "node_modules",
        "site-packages",
        "third-party",
        "third_party",
        "vendor",
    }
)
_MINIFIED_ENDINGS: tuple[str, ...] = (
    ".min.js",
    ".min.mjs",
    ".min.css",
    ".js.map",
    ".mjs.map",
    ".css.map",
)
_GENERATED_NAME_RE = re.compile(
    r"(?:\.pb\.(?:go|cc|h)|_pb2(?:_grpc)?\.pyi?|\.generated\.\w+|\.g\.dart|\.freezed\.dart|\.snap)$"
)
_GENERATED_HEADER_RE = re.compile(
    r"^\s*(?://|#|/?\*|--|;|<!--).*"
    r"(?:\bgenerated\b.*\bdo not (?:edit|modify)\b|(?<!\w)@generated\b)",
    re.IGNORECASE | re.MULTILINE,
)
_HEADER_LINES = 20

# Only bots that do upkeep. Coding agents also commit as "[bot]", but they write real fixes.
_MAINTENANCE_BOTS: frozenset[str] = frozenset(
    {
        "allcontributors",
        "dependabot",
        "dependabot-preview",
        "github-actions",
        "greenkeeper",
        "imgbot",
        "pre-commit-ci",
        "pyup-bot",
        "renovate",
        "renovate-bot",
        "snyk-bot",
    }
)


def is_maintenance_bot(author_name: str, author_email: str) -> bool:
    """Return True for bots that only update dependencies, formatting and the like."""
    name = author_name.strip().lower().removesuffix("[bot]").replace(" ", "-")
    # GitHub writes bot addresses as "<id>+<name>[bot]@users.noreply.github.com".
    account = author_email.strip().lower().split("@", 1)[0].rsplit("+", 1)[-1]
    return name in _MAINTENANCE_BOTS or account.removesuffix("[bot]") in _MAINTENANCE_BOTS


def has_generated_header(source: str) -> bool:
    """Return True if a comment at the top of the file says it was generated."""
    header = "\n".join(source.split("\n", _HEADER_LINES)[:_HEADER_LINES])
    return _GENERATED_HEADER_RE.search(header) is not None


def skipped_file_kind(file_path: str) -> str | None:
    """Return what kind of noise a file is (such as "lock files"), or None for a normal file."""
    path = PurePosixPath(file_path.lower())
    if path.name in _LOCK_FILE_NAMES or path.suffix == ".lock":
        return "lock files"
    if path.stem in _CHANGELOG_STEMS and path.suffix in _TEXT_EXTENSIONS:
        return "changelogs"
    if not _VENDOR_DIRECTORIES.isdisjoint(path.parts[:-1]):
        return "vendored files"
    if path.name.endswith(_MINIFIED_ENDINGS):
        return "minified files"
    if _GENERATED_NAME_RE.search(path.name):
        return "generated files"
    return None
