# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Verify built distributions against the project version and release tag.

Fails unless ``dist/`` holds exactly one wheel and one sdist, both carry the
``pyproject.toml`` version, the tag (``$RELEASE_TAG``, default ``v<version>``)
matches it, and the wheel ships the web UI assets and the ``stayset`` entry
point.
"""

from __future__ import annotations

import os
import sys
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path
from typing import Final

REQUIRED_WHEEL_FILES: Final = (
    "stayset/gui/assets/icon.svg",
    "stayset/gui/assets/stayset.ico",
)


class DistributionError(Exception):
    """The built distributions do not match the release."""


class DistVerifier:
    """Checks the contents of ``dist/``."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def version(self) -> str:
        """The project version from ``pyproject.toml``."""
        data = tomllib.loads((self._root / "pyproject.toml").read_text("utf-8"))
        return str(data["project"]["version"])

    def verify(self, tag: str | None) -> str:
        """Run every check and return the verified version.

        Raises:
            DistributionError: On the first mismatch.
        """
        version = self.version()
        if (tag or f"v{version}") != f"v{version}":
            raise DistributionError(f"tag {tag} does not match version {version}")
        wheels = sorted((self._root / "dist").glob("*.whl"))
        sources = sorted((self._root / "dist").glob("*.tar.gz"))
        if len(wheels) != 1 or len(sources) != 1:
            raise DistributionError("expected one wheel and one sdist in dist/")
        self._check_wheel(wheels[0], version)
        self._check_sdist(sources[0], version)
        return version

    @staticmethod
    def _check_wheel(path: Path, version: str) -> None:
        """Check the wheel's version, UI assets, and entry point."""
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            metadata = next(n for n in names if n.endswith(".dist-info/METADATA"))
            found = BytesParser().parsebytes(archive.read(metadata))["Version"]
            points = next(n for n in names if n.endswith(".dist-info/entry_points.txt"))
            entry_points = archive.read(points).decode("utf-8")
        if found != version:
            raise DistributionError(f"wheel version {found} is not {version}")
        missing = [name for name in REQUIRED_WHEEL_FILES if name not in names]
        if missing:
            raise DistributionError(f"wheel is missing {missing}")
        if "stayset = stayset.__main__:Application.main" not in entry_points:
            raise DistributionError("wheel has no stayset entry point")

    @staticmethod
    def _check_sdist(path: Path, version: str) -> None:
        """Check the sdist's version."""
        with tarfile.open(path) as archive:
            member = next(
                m for m in archive.getmembers() if m.name.endswith("PKG-INFO")
            )
            handle = archive.extractfile(member)
            if handle is None:
                raise DistributionError("sdist has no PKG-INFO")
            found = BytesParser().parsebytes(handle.read())["Version"]
        if found != version:
            raise DistributionError(f"sdist version {found} is not {version}")


class Application:
    """Command-line entry point."""

    @classmethod
    def main(cls) -> int:
        """Verify ``dist/`` in the current directory."""
        try:
            version = DistVerifier(Path.cwd()).verify(os.environ.get("RELEASE_TAG"))
        except DistributionError as err:
            sys.stderr.write(f"error: {err}\n")
            return 1
        sys.stdout.write(f"Verified wheel and sdist for version {version}\n")
        return 0


if __name__ == "__main__":
    sys.exit(Application.main())
