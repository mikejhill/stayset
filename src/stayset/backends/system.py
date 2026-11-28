"""Command execution and facts about the machine."""

from __future__ import annotations

import ctypes
import logging
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Protocol

from stayset.exceptions import BackendError, UnsupportedError

logger = logging.getLogger(__name__)

# ShellExecuteW returns a value above 32 on success.
SHELL_EXECUTE_MIN_SUCCESS: Final = 32


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Outcome of running an external command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        """Whether the command exited with status 0."""
        return self.returncode == 0


class CommandRunner(Protocol):
    """Runs external programs."""

    def run(self, args: Sequence[str], timeout_s: float | None = None) -> CommandResult:
        """Run ``args`` and capture output (``timeout_s`` overrides the default)."""
        ...

    def available(self, program: str) -> bool:
        """Whether ``program`` can be found."""
        ...


class SubprocessRunner:
    """Runs commands with :mod:`subprocess`, with a timeout and no shell."""

    def __init__(
        self, timeout_s: float = 60.0, env: Mapping[str, str] | None = None
    ) -> None:
        self._timeout_s = timeout_s
        self._env = dict(env) if env is not None else None

    def run(self, args: Sequence[str], timeout_s: float | None = None) -> CommandResult:
        """Run a command.

        Raises:
            UnsupportedError: If the program is not installed.
            BackendError: If the command times out.
        """
        if not args:
            raise ValueError("Command must not be empty")
        logger.debug("Running %s", list(args))
        try:
            completed = subprocess.run(  # noqa: S603 - argv list, never a shell
                list(args),
                capture_output=True,
                text=True,
                timeout=self._timeout_s if timeout_s is None else timeout_s,
                check=False,
                env=self._env,
            )
        except FileNotFoundError as err:
            raise UnsupportedError(f"'{args[0]}' is not installed") from err
        except subprocess.TimeoutExpired as err:
            raise BackendError(f"'{args[0]}' timed out") from err
        return CommandResult(
            completed.returncode, completed.stdout or "", completed.stderr or ""
        )

    def available(self, program: str) -> bool:
        """Look ``program`` up on PATH."""
        path = None if self._env is None else self._env.get("PATH")
        return shutil.which(program, path=path) is not None


@dataclass(frozen=True, slots=True)
class Environment:
    """Facts about the machine and user the tool is running for."""

    hostname: str
    is_windows: bool
    is_admin: bool
    home: Path
    variables: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def detect(cls) -> Environment:
        """Inspect the current process and machine."""
        return cls(
            hostname=platform.node() or os.environ.get("COMPUTERNAME", "localhost"),
            is_windows=sys.platform == "win32",
            is_admin=AdminProbe.is_admin(),
            home=Path.home(),
            variables=dict(os.environ),
        )

    def expand(self, template: str) -> Path:
        """Expand ``~`` and ``{VAR}`` placeholders in a path template.

        Raises:
            UnsupportedError: If a referenced variable is not set.
        """
        text = template
        if text.startswith("~"):
            text = str(self.home) + text[1:]
        while "{" in text:
            start = text.index("{")
            end = text.index("}", start)
            name = text[start + 1 : end]
            value = self._lookup(name)
            if value is None:
                raise UnsupportedError(f"Environment variable {name} is not set")
            text = text[:start] + value + text[end + 1 :]
        # Templates use Windows separators; "/" works on every OS.
        return Path(text.replace("\\", "/"))

    def _lookup(self, name: str) -> str | None:
        """Return an environment variable, matching names case-insensitively."""
        for key, value in self.variables.items():
            if key.upper() == name.upper():
                return value
        return None


class AdminProbe:
    """Detects administrator / root rights."""

    @staticmethod
    def is_admin() -> bool:
        """Return True when the process is elevated (Windows) or root (POSIX)."""
        if sys.platform == "win32":  # pragma: no cover - Windows only
            try:
                return bool(ctypes.windll.shell32.IsUserAnAdmin())
            except OSError:
                return False
        geteuid = getattr(os, "geteuid", None)
        return geteuid is not None and geteuid() == 0


class Elevator:  # pragma: no cover - Windows only
    """Relaunches the tool with administrator rights through the UAC prompt."""

    @staticmethod
    def relaunch(arguments: Sequence[str], *, visible: bool = True) -> bool:
        """Start ``python -m stayset <arguments>`` elevated (hidden if not ``visible``).

        Returns:
            True when Windows accepted the request.

        Raises:
            UnsupportedError: Outside Windows.
        """
        if sys.platform != "win32":
            raise UnsupportedError("Elevation is only available on Windows")
        params = subprocess.list2cmdline(["-m", "stayset", *arguments])
        result = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, None, 1 if visible else 0
        )
        return int(result) > SHELL_EXECUTE_MIN_SUCCESS
