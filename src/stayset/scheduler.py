"""Keeps settings applied automatically with a Windows scheduled task."""

from __future__ import annotations

import logging
import re
import subprocess
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from stayset.config import AppPaths
from stayset.contract import Context
from stayset.exceptions import BackendError, UnsupportedError
from stayset.models import Capability
from stayset.values import JsonObject

logger = logging.getLogger(__name__)

TASK_NAME = "Stayset\\doctor"
# Task created by releases named machine-settings; removed on install and remove.
LEGACY_TASK_NAME = "machine-settings\\doctor"


class Trigger(Enum):
    """When the scheduled doctor runs."""

    LOGON = "logon"
    DAILY = "daily"


@dataclass(frozen=True, slots=True)
class ScheduleStatus:
    """Whether the task exists, and what Windows says about it."""

    installed: bool
    detail: str = ""

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {"installed": self.installed, "detail": self.detail}


class TaskScheduler:
    """Installs, removes, and inspects the scheduled ``doctor`` task.

    The task runs ``pythonw -m stayset doctor --quiet`` (no console
    window) with the same config file, logging to ``state/doctor.log``.
    """

    def __init__(self, ctx: Context, paths: AppPaths, config: Path) -> None:
        self._ctx = ctx
        self._paths = paths
        self._config = config

    def command(self) -> list[str]:
        """The command line the task runs."""
        return [
            self._interpreter(),
            "-m",
            "stayset",
            "--config",
            str(self._config),
            "--log-file",
            str(self._paths.log),
            "doctor",
            "--quiet",
        ]

    def install(
        self, trigger: Trigger, at: str = "09:00", *, elevated: bool = True
    ) -> str:
        """Create or replace the task. Returns a summary.

        Raises:
            ValueError: If ``at`` is not ``HH:MM``.
            UnsupportedError: Where Task Scheduler is unavailable.
            BackendError: If ``schtasks`` fails.
        """
        self._require()
        if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at) is None:
            raise ValueError(f"time must be HH:MM (24h), got {at!r}")
        args = [
            "schtasks",
            "/Create",
            "/TN",
            TASK_NAME,
            "/TR",
            subprocess.list2cmdline(self.command()),
            "/SC",
            "ONLOGON" if trigger is Trigger.LOGON else "DAILY",
            "/RL",
            "HIGHEST" if elevated else "LIMITED",
            "/F",
        ]
        if trigger is Trigger.DAILY:
            args[-1:-1] = ["/ST", at]
        self._run(args)
        self._remove_legacy()
        when = "at every sign-in" if trigger is Trigger.LOGON else f"daily at {at}"
        return f"Doctor will run {when}"

    def remove(self) -> None:
        """Delete the task (no error if it does not exist)."""
        self._require()
        if self.status().installed:
            self._run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])
        self._remove_legacy()

    def _remove_legacy(self) -> None:
        """Delete the task an older ``machine-settings`` release installed."""
        query = ["schtasks", "/Query", "/TN", LEGACY_TASK_NAME]
        if self._ctx.runner.run(query).ok:
            logger.info("Removing legacy scheduled task %s", LEGACY_TASK_NAME)
            self._run(["schtasks", "/Delete", "/TN", LEGACY_TASK_NAME, "/F"])

    def status(self) -> ScheduleStatus:
        """Query the task."""
        if Capability.SCHTASKS not in self._ctx.capabilities:
            return ScheduleStatus(
                installed=False, detail="Task Scheduler is not available here"
            )
        result = self._ctx.runner.run(
            ["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"]
        )
        if not result.ok:
            return ScheduleStatus(installed=False, detail="not installed")
        return ScheduleStatus(installed=True, detail=result.stdout.strip())

    def _require(self) -> None:
        """Raise unless Task Scheduler is available."""
        if Capability.SCHTASKS not in self._ctx.capabilities:
            raise UnsupportedError("Scheduling needs Windows Task Scheduler")

    def _run(self, args: list[str]) -> None:
        """Run schtasks and raise on failure."""
        result = self._ctx.runner.run(args)
        if not result.ok:
            message = (result.stderr or result.stdout).strip()
            raise BackendError(f"schtasks failed: {message}")

    @staticmethod
    def _interpreter() -> str:
        """Return pythonw.exe when present, so the task opens no console."""
        executable = Path(sys.executable)
        windowless = executable.with_name("pythonw.exe")
        return str(windowless if windowless.exists() else executable)
