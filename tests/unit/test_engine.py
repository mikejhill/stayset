"""Tests for the doctor engine."""

from __future__ import annotations

from dataclasses import replace
from typing import override

import pytest

from stayset.backends.packages import MemoryPackages
from stayset.backends.registry import (
    Hive,
    MemoryRegistry,
    RegistryData,
    RegistryRef,
    RegKind,
    UnavailableRegistry,
)
from stayset.backends.system import CommandResult
from stayset.catalog import Catalog, CatalogLoader
from stayset.contract import Context
from stayset.engine import Doctor
from stayset.exceptions import AccessDeniedError, BackendError, JournalError
from stayset.journal import Journal
from stayset.kinds.registry import RegistryGroup, RegistrySetting
from stayset.models import (
    Action,
    ActionKind,
    ActionStatus,
    Category,
    Finding,
    Observation,
    Restart,
    Status,
)
from support.fakes import (
    BrokenRegistry,
    FakeRunner,
    LockedRegistry,
    StubbornRegistry,
)

pytestmark = pytest.mark.unit

USER = RegistryGroup(
    Category.EXPLORER, Hive.HKCU, "Software\\T", restart=Restart.EXPLORER
)
MACHINE = RegistryGroup(Category.SECURITY, Hive.HKLM, "SOFTWARE\\T")

FLAG = USER.boolean("t.flag", "Flag", "Flag", "S.", absent=False)
MODE = USER.choice("t.mode", "Mode", "Mode", "S.", {"a": 1, "b": 2})
ADMIN = MACHINE.boolean("t.admin", "Admin", "Admin", "S.")


class ExplodingSetting(RegistrySetting):
    """A plugin bug: raises something unexpected."""

    @override
    def read(self, ctx: Context) -> Observation:
        """Fail with an unexpected error."""
        raise ZeroDivisionError("plugin bug")


BOOM = ExplodingSetting(
    USER.info("t.boom", "Boom", "S.", {}), USER.ref("Boom"), FLAG.codec
)
CATALOG = Catalog([FLAG, MODE, ADMIN, BOOM])
CATALOG_AI = CatalogLoader().load()


class Harness:
    """Builders and lookups for doctor tests."""

    @staticmethod
    def doctor(ctx: Context, journal: Journal, **changes: object) -> Doctor:
        """Build a doctor over the test catalog, optionally overriding context."""
        return Doctor(CATALOG, replace(ctx, **changes) if changes else ctx, journal)

    @staticmethod
    def status_of(report_findings: tuple[Finding, ...], setting_id: str) -> Status:
        """Return the status found for one setting."""
        return next(f.status for f in report_findings if f.setting_id == setting_id)


class TestDoctorCheck:
    """Tests for DoctorCheck."""

    def test_compliant_drifted_and_order(self, ctx: Context, journal: Journal) -> None:
        """Compliant drifted and order."""
        report = Harness.doctor(ctx, journal).run(
            {"t.mode": "a", "t.flag": False}, fix=False
        )
        assert [f.setting_id for f in report.findings] == ["t.flag", "t.mode"]
        assert report.findings[0].status is Status.COMPLIANT  # absent == False
        assert report.findings[1].status is Status.DRIFTED
        assert report.findings[1].restart is Restart.EXPLORER
        assert not report.fix
        assert journal.entries() == []

    def test_check_never_writes(
        self, ctx: Context, journal: Journal, registry: MemoryRegistry
    ) -> None:
        """A check-only run never writes."""
        Harness.doctor(ctx, journal).run({"t.flag": True, "t.mode": "b"}, fix=False)
        assert registry.writes == 0

    @pytest.mark.parametrize("value", ["yes", 3, [1], {"a": 1}, 1.5])
    def test_invalid_values(
        self, ctx: Context, journal: Journal, value: object
    ) -> None:
        """Invalid desired values are reported as INVALID."""
        report = Harness.doctor(ctx, journal).run({"t.flag": value}, fix=True)
        assert report.findings[0].status is Status.INVALID

    def test_unknown_setting(self, ctx: Context, journal: Journal) -> None:
        """Unknown ids are reported with a suggestion."""
        report = Harness.doctor(ctx, journal).run({"t.flgg": True}, fix=True)
        assert report.findings[0].status is Status.UNKNOWN
        assert "t.flag" in report.findings[0].message

    def test_unsupported(self, ctx: Context, journal: Journal) -> None:
        """Settings this machine cannot support are UNSUPPORTED and still healthy."""
        report = Harness.doctor(ctx, journal, capabilities=frozenset()).run(
            {"t.flag": True}, fix=True
        )
        assert report.findings[0].status is Status.UNSUPPORTED
        assert report.healthy

    def test_only_filter(self, ctx: Context, journal: Journal) -> None:
        """The only filter limits which settings are examined."""
        report = Harness.doctor(ctx, journal).run(
            {"t.flag": True, "t.mode": "a"}, fix=False, only=["t.mode"]
        )
        assert [f.setting_id for f in report.findings] == ["t.mode"]

    def test_read_failure(self, ctx: Context, journal: Journal) -> None:
        """A failing read is reported as FAILED."""
        report = Harness.doctor(ctx, journal, registry=BrokenRegistry()).run(
            {"t.flag": True}, fix=True
        )
        assert report.findings[0].status is Status.FAILED
        assert "corrupt" in report.findings[0].message

    def test_read_access_denied(self, ctx: Context, journal: Journal) -> None:
        """A read refused for rights is reported as NEEDS_ADMIN."""

        class DeniedRead(MemoryRegistry):
            """Registry that refuses every read."""

            @override
            def read(self, ref: RegistryRef) -> RegistryData | None:
                """Refuse the read."""
                raise AccessDeniedError("denied")

        report = Harness.doctor(ctx, journal, registry=DeniedRead()).run(
            {"t.flag": True}, fix=True
        )
        assert report.findings[0].status is Status.NEEDS_ADMIN

    def test_backend_unsupported_at_runtime(
        self, ctx: Context, journal: Journal
    ) -> None:
        """Backend unsupported at runtime."""
        report = Harness.doctor(ctx, journal, registry=UnavailableRegistry("gone")).run(
            {"t.flag": True}, fix=True
        )
        assert report.findings[0].status is Status.UNSUPPORTED

    def test_plugin_exceptions_are_isolated(
        self, ctx: Context, journal: Journal
    ) -> None:
        """Plugin exceptions are isolated."""
        report = Harness.doctor(ctx, journal).run(
            {"t.boom": True, "t.flag": True}, fix=True
        )
        assert Harness.status_of(report.findings, "t.boom") is Status.FAILED
        assert "plugin bug" in report.findings[0].message
        assert Harness.status_of(report.findings, "t.flag") is Status.FIXED


class TestDoctorFix:
    """Tests for DoctorFix."""

    def test_fixes_and_journals(
        self, ctx: Context, journal: Journal, registry: MemoryRegistry
    ) -> None:
        """Fixing writes values and journals their previous state."""
        report = Harness.doctor(ctx, journal).run(
            {"t.flag": True, "t.mode": "b"}, fix=True
        )
        assert {f.status for f in report.findings} == {Status.FIXED}
        assert registry.read(FLAG.ref) == RegistryData(RegKind.DWORD, 1)
        entries = journal.entries()
        assert [e.setting_id for e in entries] == ["t.flag", "t.mode"]
        assert entries[0].before is None
        assert entries[0].after is True
        assert {e.run_id for e in entries} == {report.run_id}

    def test_second_run_is_compliant(self, ctx: Context, journal: Journal) -> None:
        """Second run is compliant."""
        Harness.doctor(ctx, journal).run({"t.flag": True}, fix=True)
        report = Harness.doctor(ctx, journal).run({"t.flag": True}, fix=True)
        assert report.findings[0].status is Status.COMPLIANT
        assert len(journal.runs()) == 1

    def test_null_removes_value(
        self, ctx: Context, journal: Journal, registry: MemoryRegistry
    ) -> None:
        """A null desired value removes the stored value."""
        registry.write(MODE.ref, RegistryData(RegKind.DWORD, 2))
        report = Harness.doctor(ctx, journal).run({"t.mode": None}, fix=True)
        assert report.findings[0].status is Status.FIXED
        assert registry.read(MODE.ref) is None

    def test_needs_admin_before_writing(
        self, ctx: Context, journal: Journal, registry: MemoryRegistry
    ) -> None:
        """Needs admin before writing."""
        user = replace(ctx.environment, is_admin=False)
        report = Harness.doctor(ctx, journal, environment=user).run(
            {"t.admin": True, "t.flag": True}, fix=True
        )
        assert Harness.status_of(report.findings, "t.admin") is Status.NEEDS_ADMIN
        assert Harness.status_of(report.findings, "t.flag") is Status.FIXED
        assert registry.read(ADMIN.ref) is None
        assert "elevated" in report.findings[0].message

    def test_write_denied(self, ctx: Context, journal: Journal) -> None:
        """A write refused for rights is reported as NEEDS_ADMIN."""
        report = Harness.doctor(ctx, journal, registry=LockedRegistry()).run(
            {"t.flag": True}, fix=True
        )
        assert report.findings[0].status is Status.NEEDS_ADMIN

    def test_value_that_does_not_stick(self, ctx: Context, journal: Journal) -> None:
        """Value that does not stick."""
        report = Harness.doctor(ctx, journal, registry=StubbornRegistry()).run(
            {"t.flag": True}, fix=True
        )
        finding = report.findings[0]
        assert finding.status is Status.FAILED
        assert "overriding" in finding.message

    def test_write_failure(self, ctx: Context, journal: Journal) -> None:
        """A failing write is reported as FAILED."""

        class FailingWrites(MemoryRegistry):
            """Registry that fails every write."""

            @override
            def write(self, ref: RegistryRef, data: RegistryData) -> None:
                """Fail the write."""
                raise BackendError("disk full")

        report = Harness.doctor(ctx, journal, registry=FailingWrites()).run(
            {"t.flag": True}, fix=True
        )
        assert report.findings[0].status is Status.FAILED
        assert report.findings[0].message == "disk full"

    def test_restarts_reported(self, ctx: Context, journal: Journal) -> None:
        """Fixes report the restarts they need and the run duration."""
        report = Harness.doctor(ctx, journal).run({"t.flag": True}, fix=True)
        assert report.restarts == [Restart.EXPLORER]
        assert report.duration_s >= 0


class TestCapture:
    """Tests for Capture."""

    def test_captures_explicit_values_only(
        self, ctx: Context, journal: Journal, registry: MemoryRegistry
    ) -> None:
        """Captures explicit values only."""
        registry.write(MODE.ref, RegistryData(RegKind.DWORD, 2))
        registry.write(ADMIN.ref, RegistryData(RegKind.DWORD, 9))  # unrecognised
        captured = Harness.doctor(ctx, journal).capture([FLAG, MODE, ADMIN])
        assert captured == {"t.mode": "b"}

    def test_include_defaults(self, ctx: Context, journal: Journal) -> None:
        """Including defaults also captures values sitting at their default."""
        captured = Harness.doctor(ctx, journal).capture(
            [FLAG, MODE], include_defaults=True
        )
        assert captured == {"t.flag": False}

    def test_skips_unreadable(self, ctx: Context, journal: Journal) -> None:
        """Capture skips settings that cannot be read."""
        assert (
            Harness.doctor(ctx, journal, registry=BrokenRegistry()).capture([FLAG])
            == {}
        )
        assert (
            Harness.doctor(ctx, journal, capabilities=frozenset()).capture([FLAG]) == {}
        )


class TestUndo:
    """Tests for Undo."""

    def test_undo_restores_and_records(
        self, ctx: Context, journal: Journal, registry: MemoryRegistry
    ) -> None:
        """Undo restores and records."""
        registry.write(MODE.ref, RegistryData(RegKind.DWORD, 1))
        engine = Harness.doctor(ctx, journal)
        engine.run({"t.flag": True, "t.mode": "b"}, fix=True)
        report = engine.undo()
        assert [f.setting_id for f in report.findings] == ["t.mode", "t.flag"]
        assert {f.status for f in report.findings} == {Status.FIXED}
        assert registry.read(FLAG.ref) is None
        assert registry.read(MODE.ref) == RegistryData(RegKind.DWORD, 1)
        runs = journal.runs()
        assert runs[0].undo_of == runs[1].run_id
        assert runs[1].undone

    def test_undo_of_undo_redoes(
        self, ctx: Context, journal: Journal, registry: MemoryRegistry
    ) -> None:
        """Undo of undo redoes."""
        engine = Harness.doctor(ctx, journal)
        engine.run({"t.flag": True}, fix=True)
        undo = engine.undo()
        engine.undo(undo.run_id)
        assert registry.read(FLAG.ref) == RegistryData(RegKind.DWORD, 1)

    def test_nothing_to_undo(self, ctx: Context, journal: Journal) -> None:
        """Undo with no runs raises JournalError."""
        with pytest.raises(JournalError):
            Harness.doctor(ctx, journal).undo()

    def test_undo_unknown_setting_and_admin(
        self, ctx: Context, journal: Journal
    ) -> None:
        """Undo unknown setting and admin."""
        Harness.doctor(ctx, journal).run({"t.admin": True, "t.flag": True}, fix=True)
        other = Doctor(
            Catalog([ADMIN]),
            replace(ctx, environment=replace(ctx.environment, is_admin=False)),
            journal,
        )
        report = other.undo()
        statuses = {f.setting_id: f.status for f in report.findings}
        assert statuses == {"t.flag": Status.UNKNOWN, "t.admin": Status.NEEDS_ADMIN}

    def test_undo_failures(self, ctx: Context, journal: Journal) -> None:
        """Undo reports NEEDS_ADMIN and FAILED restores."""
        Harness.doctor(ctx, journal).run({"t.flag": True}, fix=True)
        locked = Harness.doctor(ctx, journal, registry=LockedRegistry())
        assert locked.undo().findings[0].status is Status.NEEDS_ADMIN
        broken = Harness.doctor(ctx, journal, registry=BrokenRegistry())
        assert broken.undo().findings[0].status is Status.FAILED

    def test_observe(self, ctx: Context, journal: Journal) -> None:
        """Observe returns the observation, or the reason it is unavailable."""
        engine = Harness.doctor(ctx, journal)
        assert engine.observe(FLAG) == (Observation(value=False, present=False), "")
        assert (
            Harness.doctor(ctx, journal, capabilities=frozenset()).observe(FLAG)[0]
            is None
        )
        observation, problem = Harness.doctor(
            ctx, journal, registry=LockedRegistry()
        ).observe(FLAG)
        assert observation is not None
        assert problem == ""
        assert (
            "corrupt"
            in Harness.doctor(ctx, journal, registry=BrokenRegistry()).observe(FLAG)[1]
        )


STOP = Action(ActionKind.STOP_PROCESS, "ClickToDo")
RESTART = Action(ActionKind.RESTART_SERVICE, "WSearch")
ACTED_A = USER.boolean("t.acted_a", "ActedA", "Acted A", "S.", actions=(STOP,))
ACTED_B = USER.boolean("t.acted_b", "ActedB", "Acted B", "S.", actions=(STOP, RESTART))
APP = CATALOG_AI.get("ai.bing_search_app")
ACTION_CATALOG = Catalog([ACTED_A, ACTED_B, APP])


class TestDoctorActions:
    """Side effects declared by settings (philosophy P3)."""

    def test_check_previews_actions_without_running(
        self, ctx: Context, journal: Journal, runner: FakeRunner
    ) -> None:
        """A check lists each needed action once, as pending, and runs nothing."""
        report = Doctor(ACTION_CATALOG, ctx, journal).run(
            {"t.acted_a": True, "t.acted_b": True}, fix=False
        )
        assert [(o.action, o.status) for o in report.actions] == [
            (STOP, ActionStatus.PENDING),
            (RESTART, ActionStatus.PENDING),
        ]
        assert runner.calls == [], f"check must not run commands: {runner.calls}"

    def test_fix_runs_each_action_once(
        self, ctx: Context, journal: Journal, runner: FakeRunner
    ) -> None:
        """Two repaired settings sharing an action trigger it once."""
        report = Doctor(ACTION_CATALOG, ctx, journal).run(
            {"t.acted_a": True, "t.acted_b": True}, fix=True
        )
        kills = [c for c in runner.calls if c[0] == "taskkill"]
        assert len(kills) == 1, f"expected one taskkill, got {kills}"
        assert runner.restarted == ["WSearch"]
        assert report.healthy

    def test_compliant_settings_trigger_no_actions(
        self, ctx: Context, journal: Journal, runner: FakeRunner
    ) -> None:
        """Nothing changed means nothing restarts."""
        doctor = Doctor(ACTION_CATALOG, ctx, journal)
        doctor.run({"t.acted_a": True}, fix=True)
        runner.calls.clear()
        report = doctor.run({"t.acted_a": True}, fix=True)
        assert report.actions == ()
        assert runner.calls == []

    def test_failed_action_makes_report_unhealthy(
        self, ctx: Context, journal: Journal, runner: FakeRunner
    ) -> None:
        """A failed restart surfaces as a problem (exit code 3)."""
        runner.service_failure = CommandResult(1, "", "service is disabled")
        report = Doctor(ACTION_CATALOG, ctx, journal).run({"t.acted_b": True}, fix=True)
        assert Harness.status_of(report.findings, "t.acted_b") is Status.FIXED
        failed = [o for o in report.actions if o.status is ActionStatus.FAILED]
        assert [o.message for o in failed] == ["service is disabled"]
        assert not report.healthy, "a failed action must make the run unhealthy"

    def test_undo_runs_actions_of_restored_settings(
        self, ctx: Context, journal: Journal, runner: FakeRunner
    ) -> None:
        """Undoing a change re-runs its side effects."""
        doctor = Doctor(ACTION_CATALOG, ctx, journal)
        doctor.run({"t.acted_b": True}, fix=True)
        runner.restarted.clear()
        report = doctor.undo()
        assert runner.restarted == ["WSearch"], f"got {runner.restarted}"
        assert [o.status for o in report.actions] == [ActionStatus.DONE] * 2


class TestDoctorIrreversible:
    """Settings that Stayset cannot undo (philosophy P2)."""

    def test_check_warns_before_removal(self, ctx: Context, journal: Journal) -> None:
        """Drift on an irreversible setting says it cannot be undone."""
        report = Doctor(ACTION_CATALOG, ctx, journal).run(
            {"ai.bing_search_app": "removed"}, fix=False
        )
        assert "cannot be undone by Stayset" in report.findings[0].message

    def test_undo_of_removal_fails_with_recovery(
        self, ctx: Context, journal: Journal
    ) -> None:
        """Undo reports the Store as the way back instead of pretending."""
        doctor = Doctor(ACTION_CATALOG, ctx, journal)
        fixed = doctor.run({"ai.bing_search_app": "removed"}, fix=True)
        assert fixed.findings[0].status is Status.FIXED
        report = doctor.undo()
        finding = report.findings[0]
        assert finding.status is Status.FAILED, f"got {finding}"
        assert "Microsoft Store" in finding.message, finding.message

    def test_desired_installed_when_removed_fails(
        self, ctx: Context, journal: Journal, packages: MemoryPackages
    ) -> None:
        """Stayset never installs; asking for it is a clear failure."""
        packages.packages.clear()
        report = Doctor(ACTION_CATALOG, ctx, journal).run(
            {"ai.bing_search_app": "installed"}, fix=True
        )
        assert report.findings[0].status is Status.FAILED
        assert "cannot install" in report.findings[0].message
