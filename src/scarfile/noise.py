"""Recognise files and authors whose history says nothing about fragile code."""

from __future__ import annotations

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


def skipped_file_kind(file_path: str) -> str | None:
    """Return what kind of noise a file is (such as "lock file"), or None for a normal file."""
    path = PurePosixPath(file_path.lower())
    if path.name in _LOCK_FILE_NAMES or path.suffix == ".lock":
        return "lock file"
    if path.stem in _CHANGELOG_STEMS and path.suffix in _TEXT_EXTENSIONS:
        return "changelog"
    if not _VENDOR_DIRECTORIES.isdisjoint(path.parts[:-1]):
        return "vendored file"
    if path.name.endswith(_MINIFIED_ENDINGS):
        return "minified file"
    return None
