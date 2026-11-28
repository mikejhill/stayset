"""Post-change verification: compliance plus process and service checks."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Final

from stayset.backends.packages import POWERSHELL
from stayset.contract import Context
from stayset.exceptions import AppError
from stayset.models import (
    ACTION_TARGET_PATTERN,
    Action,
    ActionKind,
    Capability,
    DoctorReport,
)
from stayset.values import JsonObject

logger = logging.getLogger(__name__)

BYTES_PER_MB: Final = 1024 * 1024


class ProbeKind(Enum):
    """What a verification check looks at."""

    PROCESS_ABSENT = "process-absent"
    SERVICE_RUNNING = "service-running"
    PROCESS_MEMORY = "process-memory"


@dataclass(frozen=True, slots=True)
class Probe:
    """One observable check after a change."""

    kind: ProbeKind
    target: str

    def __post_init__(self) -> None:
        """Reject targets that are not plain process or service names."""
        if ACTION_TARGET_PATTERN.fullmatch(self.target) is None:
            raise ValueError(f"Probe target {self.target!r} is not a plain name")

    @classmethod
    def for_action(cls, action: Action) -> Probe | None:
        """The check that shows an action took effect."""
        if action.kind is ActionKind.STOP_PROCESS:
            return cls(ProbeKind.PROCESS_ABSENT, action.target)
        if action.kind is ActionKind.RESTART_SERVICE:
            return cls(ProbeKind.SERVICE_RUNNING, action.target)
        return None

    def describe(self) -> str:
        """What is expected, in words."""
        if self.kind is ProbeKind.PROCESS_ABSENT:
            return f"{self.target} is not running"
        if self.kind is ProbeKind.SERVICE_RUNNING:
            return f"the {self.target} service is running"
        return f"memory used by {self.target}"


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """A check's outcome; ``ok`` is None for information or when unavailable."""

    probe: Probe
    ok: bool | None
    detail: str

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "kind": self.probe.kind.value,
            "target": self.probe.target,
            "description": self.probe.describe(),
            "ok": self.ok,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class VerifyReport:
    """Compliance of the managed settings plus every check."""

    check: DoctorReport
    probes: tuple[ProbeResult, ...] = field(default_factory=tuple)

    @property
    def healthy(self) -> bool:
        """Compliant, and no check failed."""
        return self.check.healthy and all(r.ok is not False for r in self.probes)

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "healthy": self.healthy,
            "check": self.check.to_dict(),
            "probes": [result.to_dict() for result in self.probes],
        }


class Prober:
    """Runs probes through PowerShell; skipped where services are unavailable."""

    def __init__(self, ctx: Context) -> None:
        self._ctx = ctx

    @staticmethod
    def plan(groups: Iterable[Iterable[Probe]]) -> tuple[Probe, ...]:
        """De-duplicated probes in first-seen order."""
        seen: dict[Probe, None] = {}
        for probes in groups:
            for probe in probes:
                seen.setdefault(probe, None)
        return tuple(seen)

    def run_all(self, probes: Sequence[Probe]) -> tuple[ProbeResult, ...]:
        """Run every probe."""
        return tuple(self.run(probe) for probe in probes)

    def run(self, probe: Probe) -> ProbeResult:
        """Run one probe."""
        if Capability.SERVICES not in self._ctx.capabilities:
            return ProbeResult(probe, None, "not available with this backend")
        try:
            output = self._query(probe)
        except AppError as err:
            return ProbeResult(probe, None, str(err))
        if probe.kind is ProbeKind.PROCESS_ABSENT:
            count = int(output or "0")
            return ProbeResult(probe, count == 0, f"{count} running")
        if probe.kind is ProbeKind.SERVICE_RUNNING:
            status = output or "not found"
            return ProbeResult(probe, status == "Running", status)
        megabytes = int(output or "0") // BYTES_PER_MB
        return ProbeResult(probe, None, f"{megabytes:,} MB")

    def _query(self, probe: Probe) -> str:
        """Run the probe's PowerShell query and return its trimmed output."""
        name = probe.target
        scripts = {
            ProbeKind.PROCESS_ABSENT: (
                f"@(Get-Process -Name '{name}' -ErrorAction SilentlyContinue).Count"
            ),
            ProbeKind.SERVICE_RUNNING: (
                f"[string](Get-Service -Name '{name}' -ErrorAction SilentlyContinue)"
                ".Status"
            ),
            ProbeKind.PROCESS_MEMORY: (
                f"[long](Get-Process -Name '{name}' -ErrorAction SilentlyContinue "
                "| Measure-Object WorkingSet64 -Sum).Sum"
            ),
        }
        result = self._ctx.runner.run([*POWERSHELL, scripts[probe.kind]])
        if not result.ok:
            raise AppError(f"check failed: {result.stderr.strip()}")
        return result.stdout.strip()
