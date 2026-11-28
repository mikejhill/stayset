"""Running plans item by item: quarantine, journal, cancellation, and restore."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from stayset.backends.filesystem import FileSystem, InUseError
from stayset.cleanup.guard import PathGuard
from stayset.cleanup.model import (
    ItemResult,
    ItemStatus,
    JobReport,
    Plan,
    PlanItem,
    Removal,
)
from stayset.contract import Context
from stayset.exceptions import AppError, JournalError
from stayset.models import Capability
from stayset.values import JsonObject

logger = logging.getLogger(__name__)

RUN_FORMAT: Final = "%Y%m%dT%H%M%S"
# DISM and uninstallers can take many minutes.
TOOL_TIMEOUT_S: Final = 1800.0
SANDBOX_TOOLS: Final = "not available with this backend"


class CleanupJournal:
    """One JSON line per item result, so runs can be listed and restored."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        """The journal file."""
        return self._path

    def append(self, run_id: str, job: str, result: ItemResult) -> None:
        """Record one item's outcome.

        Raises:
            JournalError: If the journal cannot be written.
        """
        record = {"run": run_id, "job": job, **result.to_dict()}
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError as err:
            raise JournalError(f"Cannot write {self._path}: {err}") from err

    def records(self, run_id: str | None = None) -> list[JsonObject]:
        """Every record, or those of one run; corrupt lines are skipped."""
        if not self._path.exists():
            return []
        found: list[JsonObject] = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("Skipping a corrupt clean-up journal line")
                continue
            if isinstance(record, dict) and (
                run_id is None or record.get("run") == run_id
            ):
                found.append({str(k): v for k, v in record.items()})
        return found

    def runs(self) -> list[JsonObject]:
        """Runs newest first, with counts and quarantined items."""
        grouped: dict[str, JsonObject] = {}
        for record in self.records():
            run = str(record.get("run"))
            summary = grouped.setdefault(
                run, {"run": run, "jobs": [], "done": 0, "failed": 0, "quarantined": 0}
            )
            jobs = summary["jobs"]
            if isinstance(jobs, list) and record.get("job") not in jobs:
                jobs.append(record.get("job"))
            status = record.get("status")
            for key in ("done", "failed"):
                if status == key:
                    summary[key] = int(str(summary[key])) + 1
            if record.get("moved_to"):
                summary["quarantined"] = int(str(summary["quarantined"])) + 1
        return sorted(grouped.values(), key=lambda r: str(r["run"]), reverse=True)


@dataclass(frozen=True, slots=True)
class Quarantine:
    """A folder where removed files wait until purged."""

    root: Path

    def target(self, run_id: str, path: Path) -> Path:
        """Where a file goes for one run (drive letter kept as a folder)."""
        drive = path.drive.rstrip(":").replace("\\", "") or "root"
        return self.root.joinpath(run_id, drive, *path.parts[1:])

    def restore(
        self, files: FileSystem, journal: CleanupJournal, run_id: str
    ) -> list[str]:
        """Move a run's quarantined files back; return problems.

        Raises:
            JournalError: If the run has no quarantined files.
        """
        moved = [r for r in journal.records(run_id) if r.get("moved_to")]
        if not moved:
            raise JournalError(f"Run {run_id} has nothing in quarantine")
        problems: list[str] = []
        for record in moved:
            source, original = Path(str(record["moved_to"])), Path(str(record["path"]))
            if files.exists(original):
                problems.append(f"{original} exists again; kept the quarantined copy")
                continue
            if not files.exists(source):
                problems.append(f"{source} was purged")
                continue
            try:
                files.move(source, original)
            except AppError as err:
                problems.append(str(err))
        return problems

    def purge(
        self, files: FileSystem, older_than: timedelta, now: datetime
    ) -> list[str]:
        """Delete quarantined runs older than ``older_than``; return their ids."""
        purged: list[str] = []
        if not files.exists(self.root):
            return purged
        runs = [e for e in files.walk(self.root, prune=lambda _d: True) if e.is_dir]
        for run in runs:
            try:
                stamp = datetime.strptime(run.path.name[:15], RUN_FORMAT).replace(
                    tzinfo=UTC
                )
            except ValueError:
                continue
            if now - stamp < older_than:
                continue
            entries = list(files.walk(run.path))
            for entry in sorted(entries, key=lambda e: len(e.path.parts), reverse=True):
                files.delete(entry.path)
            files.delete(run.path)
            purged.append(run.path.name)
        return purged


class CleanupRunner:
    """Executes plans one item at a time, re-checking safety before each."""

    def __init__(
        self,
        ctx: Context,
        journal: CleanupJournal,
        quarantine: Quarantine,
        guard_for: Callable[[Plan], PathGuard],
        *,
        cancel: threading.Event | None = None,
    ) -> None:
        self._ctx = ctx
        self._files = ctx.files
        self._journal = journal
        self._quarantine = quarantine
        self._guard_for = guard_for
        self._cancel = cancel or threading.Event()

    @staticmethod
    def new_run_id(now: datetime) -> str:
        """A sortable, unique run id such as ``20261128T191500.123456``."""
        return f"{now.strftime(RUN_FORMAT)}.{now.microsecond:06d}"

    def run(
        self,
        plans: Sequence[Plan],
        run_id: str,
        progress: Callable[[int, int], None] | None = None,
    ) -> list[JobReport]:
        """Run every plan; stop between items when cancelled."""
        total = sum(len(plan.items) for plan in plans)
        done = 0
        reports: list[JobReport] = []
        for plan in plans:
            results: list[ItemResult] = []
            guard = self._guard_for(plan)
            for item in plan.items:
                if self._cancel.is_set():
                    reports.append(
                        JobReport(run_id, plan, tuple(results), cancelled=True)
                    )
                    return reports
                result = self._execute(item, guard, run_id)
                self._journal.append(run_id, plan.job.id, result)
                results.append(result)
                done += 1
                if progress is not None:
                    progress(done, total)
            reports.append(JobReport(run_id, plan, tuple(results)))
        return reports

    def _execute(self, item: PlanItem, guard: PathGuard, run_id: str) -> ItemResult:
        """Run one item, turning expected failures into results."""
        try:
            if item.removal in {Removal.QUARANTINE, Removal.DELETE}:
                return self._file(item, guard, run_id)
            return self._tool(item)
        except InUseError as err:
            return ItemResult(item, ItemStatus.SKIPPED, str(err))
        except AppError as err:
            return ItemResult(item, ItemStatus.FAILED, str(err))

    def _file(self, item: PlanItem, guard: PathGuard, run_id: str) -> ItemResult:
        """Quarantine or delete one file after re-checking it."""
        path = item.path
        if path is None:
            return ItemResult(item, ItemStatus.FAILED, "file item without a path")
        refusal = guard.refusal(path)
        if refusal is not None:
            return ItemResult(item, ItemStatus.SKIPPED, refusal)
        if not self._files.exists(path):
            return ItemResult(item, ItemStatus.SKIPPED, "already gone")
        if item.removal is Removal.DELETE:
            self._files.delete(path)
            return ItemResult(item, ItemStatus.DONE)
        target = self._quarantine.target(run_id, path)
        self._files.move(path, target)
        return ItemResult(item, ItemStatus.DONE, moved_to=target)

    def _tool(self, item: PlanItem) -> ItemResult:
        """Run a tool step where system tools may run."""
        if Capability.SERVICES not in self._ctx.capabilities:
            return ItemResult(item, ItemStatus.SKIPPED, SANDBOX_TOOLS)
        result = self._ctx.runner.run(list(item.command), timeout_s=TOOL_TIMEOUT_S)
        if not result.ok:
            detail = (result.stderr or result.stdout).strip()[:300]
            return ItemResult(
                item, ItemStatus.FAILED, detail or f"exit {result.returncode}"
            )
        return ItemResult(item, ItemStatus.DONE)


class Clock:
    """The current time, injectable for tests."""

    def __init__(self, fixed: datetime | None = None) -> None:
        self._fixed = fixed

    def now(self) -> datetime:
        """Now in UTC."""
        return self._fixed or datetime.now(UTC)
