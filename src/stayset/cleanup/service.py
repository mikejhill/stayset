"""Clean-up use cases: plan, confirm, run, restore, purge, and uninstall."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path
from typing import Final

from stayset.cleanup.apps import (
    AppInventory,
    InstalledApp,
    UninstallPlanner,
    UninstallRunner,
)
from stayset.cleanup.builtin import BUILTIN_JOBS
from stayset.cleanup.guard import PathGuard
from stayset.cleanup.jobs import FileJob, JobCatalog, PlanContext, PlanOptions
from stayset.cleanup.model import Confirmation, JobInfo, JobReport, Plan
from stayset.cleanup.runner import CleanupJournal, CleanupRunner, Clock, Quarantine
from stayset.contract import Context
from stayset.exceptions import AppError, ConfigurationError
from stayset.values import JsonShape

PURGE_AFTER_DAYS: Final = 7


class ConfirmationRequiredError(AppError):
    """A plan needs the person's confirmation before it runs."""

    def __init__(self, plans: Sequence[Plan]) -> None:
        self.plans = tuple(plans)
        parts = [
            f"{p.job.id} (type {p.plan_id})"
            if p.confirmation is Confirmation.TYPED
            else f"{p.job.id} (--yes)"
            for p in plans
        ]
        super().__init__("Confirmation needed for: " + ", ".join(parts))


@dataclass(frozen=True, slots=True)
class Consent:
    """What the person agreed to.

    Attributes:
        yes: Simple plans may run.
        plan_ids: Typed plan fingerprints the person entered.
        unattended: A scheduled run: skip plans that need a typed confirmation.
    """

    yes: bool = False
    plan_ids: frozenset[str] = field(default_factory=frozenset)
    unattended: bool = False

    def allows(self, plan: Plan) -> bool:
        """Whether this consent covers ``plan``."""
        if plan.confirmation is Confirmation.NONE:
            return True
        if plan.confirmation is Confirmation.TYPED:
            return plan.plan_id in self.plan_ids
        return self.yes or plan.plan_id in self.plan_ids


class CleanupService:
    """Everything the clean-up section of the CLI and the app can do."""

    def __init__(
        self,
        ctx: Context,
        state: Path,
        quarantine_root: Callable[[], Path],
        clock: Clock | None = None,
    ) -> None:
        self._ctx = ctx
        self._journal = CleanupJournal(state / "cleanup.jsonl")
        self._quarantine_root = quarantine_root
        self._clock = clock or Clock()
        self._catalog = JobCatalog(BUILTIN_JOBS)
        self._cancel = threading.Event()

    @property
    def quarantine(self) -> Quarantine:
        """Where quarantined files wait."""
        return Quarantine(self._quarantine_root())

    def jobs(self) -> list[JobInfo]:
        """Every job."""
        return [job.info for job in self._catalog]

    def plans(self, job_ids: Sequence[str], options: PlanOptions) -> list[Plan]:
        """Plan each job without changing anything.

        Raises:
            ConfigurationError: For an unknown job.
        """
        env = PlanContext(
            self._ctx,
            self._ctx.files,
            self._clock.now().timestamp(),
            (self.quarantine.root,),
        )
        return [self._catalog.get(job_id).plan(env, options) for job_id in job_ids]

    def profile(
        self, profiles: Mapping[str, object], name: str
    ) -> tuple[list[str], PlanOptions]:
        """Jobs and options from a configured profile.

        Raises:
            ConfigurationError: If the profile is missing or malformed.
        """
        raw = JsonShape.as_object(profiles.get(name))
        if raw is None:
            known = ", ".join(sorted(profiles)) or "none"
            raise ConfigurationError(
                f"No clean-up profile {name!r} (configured: {known})"
            )
        jobs = JsonShape.as_list(raw.get("jobs")) or []
        age = raw.get("min_age_days")
        options = PlanOptions(
            min_age_days=age
            if isinstance(age, int) and not isinstance(age, bool)
            else None,
            delete=raw.get("delete") is True,
        )
        return [str(job) for job in jobs], options

    def run(
        self,
        job_ids: Sequence[str],
        options: PlanOptions,
        consent: Consent,
        progress: Callable[[int, int], None] | None = None,
    ) -> list[JobReport]:
        """Re-plan, check consent, and run.

        Raises:
            ConfirmationRequiredError: If any plan lacks consent (attended runs).
        """
        plans = [p for p in self.plans(job_ids, options) if p.items]
        if consent.unattended:
            plans = [p for p in plans if p.confirmation is not Confirmation.TYPED]
        missing = [p for p in plans if not consent.allows(p)]
        if missing:
            raise ConfirmationRequiredError(missing)
        self._cancel.clear()
        runner = CleanupRunner(
            self._ctx, self._journal, self.quarantine, self._guard, cancel=self._cancel
        )
        return runner.run(plans, CleanupRunner.new_run_id(self._clock.now()), progress)

    def cancel(self) -> None:
        """Stop a running clean-up after the current item."""
        self._cancel.set()

    def runs(self) -> list[dict[str, object]]:
        """Past clean-up runs, newest first."""
        return self._journal.runs()

    def restore(self, run_id: str) -> list[str]:
        """Put a run's quarantined files back; return problems."""
        return self.quarantine.restore(self._ctx.files, self._journal, run_id)

    def purge(self, older_than_days: int = PURGE_AFTER_DAYS) -> list[str]:
        """Delete quarantined runs older than the given age; return their ids."""
        return self.quarantine.purge(
            self._ctx.files, timedelta(days=older_than_days), self._clock.now()
        )

    def apps(self) -> list[InstalledApp]:
        """Installed apps, protected ones marked."""
        return AppInventory(self._ctx).apps()

    def uninstall_plan(self, app_ids: Sequence[str]) -> Plan:
        """What uninstalling these apps would do."""
        return UninstallPlanner(self.apps()).plan(app_ids)

    def uninstall(
        self, app_ids: Sequence[str], consent: Consent, *, restore_point: bool = True
    ) -> JobReport:
        """Uninstall after a typed confirmation of the plan's fingerprint.

        Raises:
            ConfirmationRequiredError: Without the plan's fingerprint.
        """
        plan = self.uninstall_plan(app_ids)
        typed = replace(consent, yes=False)
        if plan.items and plan.plan_id not in typed.plan_ids:
            raise ConfirmationRequiredError([plan])
        report = UninstallRunner(self._ctx).run(
            plan,
            CleanupRunner.new_run_id(self._clock.now()),
            restore_point=restore_point,
        )
        for result in report.results:
            self._journal.append(report.run_id, plan.job.id, result)
        return report

    def _guard(self, plan: Plan) -> PathGuard:
        """The guard a plan's files are re-checked against at run time."""
        job = self._catalog.get(plan.job.id)
        roots: list[Path] = []
        if isinstance(job, FileJob):
            for template in job.roots:
                try:
                    roots.append(self._ctx.environment.expand(template))
                except AppError:
                    continue
        env = self._ctx.environment
        return PathGuard.for_environment(
            roots, env.variables, env.home, (self.quarantine.root,)
        )
