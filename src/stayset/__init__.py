"""Stayset: Windows settings that stay set."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    # pyproject.toml is the single source; Release Please bumps it.
    __version__ = version("stayset")
except PackageNotFoundError:  # pragma: no cover - running from an unbuilt tree
    __version__ = "0.1.0"  # x-release-please-version
