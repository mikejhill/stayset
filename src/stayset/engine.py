"""The doctor: compares the machine with the config, repairs drift, and undoes."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TypeGuard

from stayset.actions import ActionPlanner, ActionRunner
from stayset.catalog import Catalog
from stayset.contract import Context, Setting, Verification
from stayset.exceptions import (
    AccessDeniedError,
    AppError,
    UnknownSettingError,
    UnsupportedError,
)
from stayset.journal import Journal, JournalEntry
from stayset.models import (
    ActionOutcome,
    DoctorReport,
    Finding,
    Observation,
    Status,
)
from stayset.values import Scalar

logger = logging.getLogger(__name__)

_SYSTEM_ERRORS = (AppError, OSError, ValueError)


@dataclass(frozen=True, slots=True)
class _RunInfo:
    """Per-run facts shared by every setting a doctor run examines."""

    run_id: str
    source: str
    fix: bool


class Doctor:
    """Examines settings against desired values and optionally fixes them."""

    def __init__(self, catalog: Catalog, ctx: Context, journal: Journal) -> None:
        self._catalog = catalog
        self._ctx = ctx
        self._journal = journal

    def run(
        self,
        desired: Mapping[str, object],
        *,
        fix: bool,
        only: Sequence[str] = (),
        source: str = "doctor",
    ) -> DoctorReport:
        """Examine every managed setting (optionally filtered by ``only``)."""
        started = time.perf_counter()
        run = _RunInfo(self._journal.new_run_id(), source, fix=fix)
        selected = {s.id for s in self._catalog.select(only)} if only else None
        findings: list[Finding] = []
        for setting_id in sorted(desired):
            if selected is not None and setting_id not in selected:
                continue
            findings.append(self._examine_id(setting_id, desired[setting_id], run))
        logger.info("Doctor examined %d settings", len(findings))
        trigger = Status.FIXED if fix else Status.DRIFTED
        actions = self._actions(findings, trigger, run_them=fix)
        return DoctorReport(
            run.run_id,
            fix=fix,
            findings=tuple(findings),
            duration_s=time.perf_counter() - started,
            actions=actions,
        )

    def observe(self, setting: Setting) -> tuple[Observation | None, str]:
        """Read a setting for display. Returns ``(observation, problem)``."""
        reason = setting.unsupported_reason(self._ctx)
        if reason is not None:
            return None, reason
        try:
            return setting.read(self._ctx), ""
        except AccessDeniedError as err:
            return None, str(err)
        except _SYSTEM_ERRORS as err:
            return None, str(err)

    def capture(
        self, settings: Sequence[Setting], *, include_defaults: bool = False
    ) -> dict[str, Scalar]:
        """Current values of settings that hold an explicit, recognised value.

        With ``include_defaults``, settings sitting at a known Windows default
        are captured as well.
        """
        captured: dict[str, Scalar] = {}
        for setting in settings:
            observation, _ = self.observe(setting)
            if observation is None or observation.value is None:
                continue
            if observation.present or include_defaults:
                captured[setting.id] = observation.value
        return captured

    def undo(self, run_id: str | None = None) -> DoctorReport:
        """Restore every setting a run changed, newest change first."""
        started = time.perf_counter()
        target = self._journal.find(run_id)
        undo_id = self._journal.new_run_id()
        findings = [
            self._restore(entry, undo_id, target.run_id)
            for entry in reversed(target.entries)
        ]
        return DoctorReport(
            undo_id,
            fix=True,
            findings=tuple(findings),
            duration_s=time.perf_counter() - started,
            actions=self._actions(findings, Status.FIXED, run_them=True),
        )

    # Internals

    def _actions(
        self, findings: Sequence[Finding], trigger: Status, *, run_them: bool
    ) -> tuple[ActionOutcome, ...]:
        """Run (or preview) the side effects of settings with ``trigger`` status."""
        groups = [
            self._catalog.get(f.setting_id).info.actions
            for f in findings
            if f.status is trigger and f.setting_id in self._catalog
        ]
        planned = ActionPlanner.collect(groups)
        runner = ActionRunner(self._ctx)
        return runner.run_all(planned) if run_them else runner.preview(planned)

    def _examine_id(self, setting_id: str, desired: object, run: _RunInfo) -> Finding:
        """Examine one setting by id, turning any unexpected error into a finding."""
        try:
            setting = self._catalog.get(setting_id)
        except UnknownSettingError as err:
            return Finding(setting_id, Status.UNKNOWN, message=str(err))
        try:
            return self._examine(setting, desired, run)
        except Exception as err:  # Boundary: one broken setting must not stop the run
            logger.exception("Setting %s raised unexpectedly", setting_id)
            return Finding(
                setting_id, Status.FAILED, message=f"internal error: {err!r}"
            )

    def _examine(self, setting: Setting, desired: object, run: _RunInfo) -> Finding:
        """Validate a desired value, then examine the setting against it."""
        problems = setting.validate(desired)
        if problems or not self._is_scalar(desired):
            return Finding(setting.id, Status.INVALID, message="; ".join(problems))
        return self._examine_value(setting, desired, run)

    def _examine_value(
        self, setting: Setting, desired: Scalar | None, run: _RunInfo
    ) -> Finding:
        """Compare one setting with its desired value, fixing drift when asked."""
        reason = setting.unsupported_reason(self._ctx)
        if reason is not None:
            return Finding(setting.id, Status.UNSUPPORTED, desired, message=reason)

        # Compare with the machine
        check = self._verify(setting, desired)
        if isinstance(check, Finding):
            return check
        if check.ok:
            return Finding(setting.id, Status.COMPLIANT, desired, check.observation)
        if not run.fix:
            return Finding(
                setting.id,
                Status.DRIFTED,
                desired,
                check.observation,
                self._irreversible_note(setting),
                restart=setting.info.restart,
            )

        # Repair
        if setting.info.requires_admin and not self._ctx.environment.is_admin:
            return Finding(
                setting.id,
                Status.NEEDS_ADMIN,
                desired,
                check.observation,
                "run from an elevated terminal (or doctor --elevate)",
            )
        return self._fix(setting, desired, run, check.observation)

    @staticmethod
    def _is_scalar(value: object) -> TypeGuard[Scalar | None]:
        """Return True for values a setting can hold (bool, int, str, or None)."""
        return value is None or isinstance(value, bool | int | str)

    def _verify(
        self, setting: Setting, desired: Scalar | None
    ) -> Verification | Finding:
        """Read and compare a setting, or return the finding for a failed read."""
        try:
            return setting.verify(self._ctx, desired)
        except AccessDeniedError as err:
            return Finding(setting.id, Status.NEEDS_ADMIN, desired, message=str(err))
        except UnsupportedError as err:
            return Finding(setting.id, Status.UNSUPPORTED, desired, message=str(err))
        except _SYSTEM_ERRORS as err:
            return Finding(setting.id, Status.FAILED, desired, message=str(err))

    def _fix(
        self,
        setting: Setting,
        desired: Scalar | None,
        run: _RunInfo,
        before: Observation,
    ) -> Finding:
        """Journal, apply, and re-verify one drifted setting."""
        restart = setting.info.restart
        try:
            snapshot = setting.snapshot(self._ctx)
            self._journal.append(
                JournalEntry(
                    run.run_id,
                    self._journal.now(),
                    run.source,
                    setting.id,
                    snapshot,
                    desired,
                )
            )
            setting.apply(self._ctx, desired)
            after = setting.verify(self._ctx, desired)
        except AccessDeniedError as err:
            return Finding(setting.id, Status.NEEDS_ADMIN, desired, before, str(err))
        except _SYSTEM_ERRORS as err:
            return Finding(setting.id, Status.FAILED, desired, before, str(err))
        if not after.ok:
            return Finding(
                setting.id,
                Status.FAILED,
                desired,
                after.observation,
                "applied, but reading it back gave a different value "
                "(another policy or app may be overriding it)",
            )
        return Finding(
            setting.id,
            Status.FIXED,
            desired,
            after.observation,
            self._irreversible_note(setting),
            restart=restart,
        )

    @staticmethod
    def _irreversible_note(setting: Setting) -> str:
        """Warn that a change cannot be undone, with the recovery path."""
        if setting.info.reversible:
            return ""
        return f"cannot be undone by Stayset. {setting.info.recovery}"

    def _restore(self, entry: JournalEntry, undo_id: str, target: str) -> Finding:
        """Put one journaled setting back to its value from before the run."""
        try:
            setting = self._catalog.get(entry.setting_id)
        except UnknownSettingError as err:
            return Finding(entry.setting_id, Status.UNKNOWN, message=str(err))
        if setting.info.requires_admin and not self._ctx.environment.is_admin:
            return Finding(setting.id, Status.NEEDS_ADMIN, message="needs elevation")
        try:
            current = setting.snapshot(self._ctx)
            setting.restore(self._ctx, entry.before)
            # Journal only successful restores, so a failed undo can be retried.
            self._journal.append(
                JournalEntry(
                    undo_id,
                    self._journal.now(),
                    "undo",
                    setting.id,
                    current,
                    entry.before,
                    undo_of=target,
                )
            )
            observation = setting.read(self._ctx)
        except AccessDeniedError as err:
            return Finding(setting.id, Status.NEEDS_ADMIN, message=str(err))
        except _SYSTEM_ERRORS as err:
            return Finding(setting.id, Status.FAILED, message=str(err))
        return Finding(
            setting.id,
            Status.FIXED,
            observation.value,
            observation,
            "restored",
            restart=setting.info.restart,
        )
