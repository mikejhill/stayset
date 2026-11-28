"""The Job contract and the file and tool jobs built on it."""

from __future__ import annotations

import fnmatch
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, override

from stayset.backends.filesystem import FileSystem
from stayset.cleanup.guard import PathGuard
from stayset.cleanup.model import JobInfo, Plan, PlanItem, Removal, Skipped
from stayset.contract import Context
from stayset.exceptions import AppError, ConfigurationError
from stayset.models import Capability
from stayset.verify import Probe, ProbeKind, Prober

logger = logging.getLogger(__name__)

SECONDS_PER_DAY: Final = 86_400
DEFAULT_MAX_ITEMS: Final = 200_000
SANDBOX_NOTE: Final = "tools never run with this backend; they are listed only"


@dataclass(frozen=True, slots=True)
class PlanOptions:
    """Per-run choices shared by every job.

    Attributes:
        min_age_days: Override the job's age threshold.
        delete: Delete permanently instead of quarantining (irreversible).
        max_items: Stop planning after this many items.
    """

    min_age_days: int | None = None
    delete: bool = False
    max_items: int = DEFAULT_MAX_ITEMS


@dataclass(frozen=True, slots=True)
class PlanContext:
    """What a job may use while planning."""

    ctx: Context
    files: FileSystem
    now: float
    protected: tuple[Path, ...] = ()


class Job(ABC):
    """A one-shot clean-up: describe it, plan it, and let the runner execute it."""

    @property
    @abstractmethod
    def info(self) -> JobInfo:
        """What the job is."""

    @abstractmethod
    def plan(self, env: PlanContext, options: PlanOptions) -> Plan:
        """Everything the job would do, without doing it."""


@dataclass(frozen=True, slots=True)
class FileJob(Job):
    r"""Removes files under declared roots that match patterns and are old enough.

    Attributes:
        meta: What the job is.
        roots: Folder templates (``{TEMP}``, ``{LOCALAPPDATA}\\CrashDumps``).
        min_age_days: Files modified more recently are kept.
        patterns: File-name globs to include.
        busy_processes: Programs that must be closed (by image name).
    """

    meta: JobInfo
    roots: tuple[str, ...]
    min_age_days: int = 0
    patterns: tuple[str, ...] = ("*",)
    busy_processes: tuple[str, ...] = ()

    @override
    @property
    def info(self) -> JobInfo:
        """What the job is."""
        return self.meta

    @override
    def plan(self, env: PlanContext, options: PlanOptions) -> Plan:
        """Walk each root once, keeping only allowed, old-enough, unlinked files."""
        roots, skipped = self._roots(env)
        warnings = self._busy(env)
        if warnings:
            return Plan(self.meta, (), tuple(skipped), tuple(warnings))
        guard = PathGuard.for_environment(
            roots,
            env.ctx.environment.variables,
            env.ctx.environment.home,
            env.protected,
        )
        days = (
            self.min_age_days if options.min_age_days is None else options.min_age_days
        )
        cutoff = env.now - days * SECONDS_PER_DAY
        removal = Removal.DELETE if options.delete else Removal.QUARANTINE
        items: list[PlanItem] = []
        recent = 0
        for root in roots:
            for entry in env.files.walk(
                root, prune=lambda d: self._repository(env, d, skipped)
            ):
                if entry.is_link:
                    skipped.append(
                        Skipped(str(entry.path), "link or junction (not followed)")
                    )
                    continue
                if entry.is_dir or not self._matches(entry.path.name):
                    continue
                if (reason := guard.refusal(entry.path)) is not None:
                    skipped.append(Skipped(str(entry.path), reason))
                    continue
                if entry.modified > cutoff:
                    recent += 1
                    continue
                items.append(
                    PlanItem(
                        str(entry.path),
                        str(entry.path),
                        removal,
                        entry.size,
                        entry.path,
                    )
                )
                if len(items) >= options.max_items:
                    warnings.append(
                        f"Stopped at {options.max_items} items; run again for more"
                    )
                    return Plan(
                        self.meta, tuple(items), tuple(skipped), tuple(warnings)
                    )
        if recent:
            skipped.append(
                Skipped(f"{recent} file(s)", f"changed in the last {days} day(s)")
            )
        return Plan(self.meta, tuple(items), tuple(skipped), tuple(warnings))

    def _roots(self, env: PlanContext) -> tuple[list[Path], list[Skipped]]:
        """Expanded roots that exist; the rest become skip notes."""
        roots: list[Path] = []
        skipped: list[Skipped] = []
        for template in self.roots:
            try:
                root = env.ctx.environment.expand(template)
            except AppError as err:
                skipped.append(Skipped(template, str(err)))
                continue
            if env.files.exists(root):
                roots.append(root)
        return roots, skipped

    def _busy(self, env: PlanContext) -> list[str]:
        """A warning per required-closed program that is running."""
        if not self.busy_processes:
            return []
        prober = Prober(env.ctx)
        warnings = []
        for name in self.busy_processes:
            result = prober.run(Probe(ProbeKind.PROCESS_ABSENT, name))
            if result.ok is False:
                warnings.append(f"Close {name} first: its files are in use")
        return warnings

    @staticmethod
    def _repository(env: PlanContext, folder: Path, skipped: list[Skipped]) -> bool:
        """Never descend into a source repository."""
        if env.files.exists(folder / ".git"):
            skipped.append(Skipped(str(folder), "source repository"))
            return True
        return False

    def _matches(self, name: str) -> bool:
        """Whether a file name matches one of the patterns."""
        return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in self.patterns)


@dataclass(frozen=True, slots=True)
class ToolStep:
    """One supported tool invocation.

    Attributes:
        description: What it does.
        command: Program and arguments.
        size_probe: A PowerShell expression printing the bytes it would free.
    """

    description: str
    command: tuple[str, ...]
    size_probe: str = ""


@dataclass(frozen=True, slots=True)
class ToolJob(Job):
    """Runs the tools Windows or a package manager provides for its own clean-up."""

    meta: JobInfo
    steps: tuple[ToolStep, ...] = field(default_factory=tuple)

    @override
    @property
    def info(self) -> JobInfo:
        """What the job is."""
        return self.meta

    @override
    def plan(self, env: PlanContext, options: PlanOptions) -> Plan:
        """List each available tool; tools never run while planning except probes."""
        del options
        items: list[PlanItem] = []
        skipped: list[Skipped] = []
        warnings: list[str] = []
        live = Capability.SERVICES in env.ctx.capabilities
        if not live:
            warnings.append(SANDBOX_NOTE)
        for step in self.steps:
            program = step.command[0]
            if live and not env.ctx.runner.available(program):
                skipped.append(Skipped(step.description, f"{program} is not installed"))
                continue
            size = self._size(env, step) if live else None
            key = f"{self.meta.id}:{program}"
            items.append(
                PlanItem(key, step.description, Removal.TOOL, size, None, step.command)
            )
        return Plan(self.meta, tuple(items), tuple(skipped), tuple(warnings))

    @staticmethod
    def _size(env: PlanContext, step: ToolStep) -> int | None:
        """Bytes the step would free, when it has a probe."""
        if not step.size_probe:
            return None
        result = env.ctx.runner.run(
            [
                "powershell.exe",
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                step.size_probe,
            ]
        )
        text = result.stdout.strip()
        return int(text) if result.ok and re.fullmatch(r"\d+", text) else None


class JobCatalog:
    """Jobs by id."""

    def __init__(self, jobs: Sequence[Job]) -> None:
        self._jobs = {job.info.id: job for job in jobs}

    def __iter__(self) -> Iterator[Job]:
        """Jobs in id order."""
        return iter(sorted(self._jobs.values(), key=lambda j: j.info.id))

    def get(self, job_id: str) -> Job:
        """A job by id.

        Raises:
            ConfigurationError: For an unknown id.
        """
        job = self._jobs.get(job_id)
        if job is None:
            known = ", ".join(sorted(self._jobs))
            raise ConfigurationError(f"Unknown clean-up job {job_id!r}. Known: {known}")
        return job
