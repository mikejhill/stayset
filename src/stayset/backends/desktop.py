"""Desktop integration: opening files and the Start-menu shortcut."""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Final, Protocol

from stayset.backends.packages import POWERSHELL
from stayset.backends.system import CommandRunner
from stayset.exceptions import BackendError, UnsupportedError

logger = logging.getLogger(__name__)

SHORTCUT_NAME: Final = "Stayset.lnk"


class DesktopBackend(Protocol):
    """Opens files for the person."""

    def open_path(self, path: Path) -> None:
        """Open a file with its default program."""
        ...


class WindowsDesktop:  # pragma: no cover - opens real programs
    """Opens files with their associated programs."""

    def open_path(self, path: Path) -> None:
        """Open with the program Windows associates with the file."""
        startfile = getattr(os, "startfile", None)
        if startfile is None:
            raise UnsupportedError("Opening files needs Windows")
        startfile(str(path))


class PlainDesktop:
    """Outside Windows: nothing to open with."""

    def open_path(self, path: Path) -> None:
        """Raise: no file associations here.

        Raises:
            UnsupportedError: Always.
        """
        raise UnsupportedError(f"Open {path} in your editor")


class StartMenuShortcut:
    """Creates and removes the Stayset shortcut in the user's Start menu."""

    def __init__(self, runner: CommandRunner, variables: Mapping[str, str]) -> None:
        self._runner = runner
        self._variables = {key.upper(): value for key, value in variables.items()}

    @property
    def path(self) -> Path:
        """Where the shortcut lives.

        Raises:
            UnsupportedError: Without an APPDATA folder.
        """
        appdata = self._variables.get("APPDATA", "")
        if appdata == "":
            raise UnsupportedError("No APPDATA folder for a Start-menu shortcut")
        return Path(appdata) / "Microsoft/Windows/Start Menu/Programs" / SHORTCUT_NAME

    def installed(self) -> bool:
        """Whether the shortcut exists."""
        try:
            return self.path.is_file()
        except UnsupportedError:
            return False

    def install(self, icon: Path) -> Path:
        """Create or replace the shortcut; it opens ``stayset ui`` with no console.

        Raises:
            BackendError: If PowerShell cannot create it.
        """
        target, arguments = self.command()
        values = [str(self.path), target, arguments, str(icon)]
        quoted = [v.replace("'", "''") for v in values]
        script = (
            "$s = (New-Object -ComObject WScript.Shell)"
            f".CreateShortcut('{quoted[0]}'); "
            f"$s.TargetPath = '{quoted[1]}'; $s.Arguments = '{quoted[2]}'; "
            f"$s.IconLocation = '{quoted[3]}'; "
            "$s.Description = 'Stayset: Windows settings that stay set'; $s.Save()"
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        result = self._runner.run([*POWERSHELL, script])
        if not result.ok:
            raise BackendError(f"Cannot create the shortcut: {result.stderr.strip()}")
        return self.path

    def remove(self) -> bool:
        """Delete the shortcut; return whether one existed."""
        if not self.installed():
            return False
        self.path.unlink()
        return True

    @staticmethod
    def command(executable: str = sys.executable) -> tuple[str, str]:
        """``pythonw.exe`` (no console) and ``-m stayset ui``."""
        windowless = Path(executable).with_name("pythonw.exe")
        target = windowless if windowless.exists() else Path(executable)
        return str(target), "-m stayset ui"


class RecordingDesktop:
    """Records what would have been opened (tests and the sandbox)."""

    def __init__(self) -> None:
        self.opened: list[tuple[str, str]] = []

    def open_path(self, path: Path) -> None:
        """Record a file."""
        self.opened.append(("path", str(path)))
