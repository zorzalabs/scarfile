"""Look up the installed version of scarfile."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version


def installed_version() -> str:
    """Return the version of the installed package, or "unknown" if it isn't installed."""
    try:
        return version("scarfile")
    except PackageNotFoundError:
        return "unknown"
