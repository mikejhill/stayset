"""Tests for the service facade, scheduler, rendering, CLI parsing, and API router."""

from __future__ import annotations

import io
import json
from dataclasses import replace
from pathlib import Path

import pytest

from stayset.backends.system import CommandResult
from stayset.cli import CliParser
from stayset.config import AppPaths
from stayset.contract import Context
from stayset.exceptions import (
    BackendError,
    ConfigurationError,
    InvalidValueError,
    UnknownSettingError,
    UnsupportedError,
)
from stayset.invocation import (
    ConfigAction,
    ConfigCommand,
    DoctorCommand,
    ListCommand,
    ScheduleAction,
    ScheduleCommand,
    SetCommand,
)
from stayset.models import (
    Category,
    DoctorReport,
    Finding,
    Observation,
    Restart,
    Status,
)
from stayset.render import Palette, Renderer
from stayset.scheduler import LEGACY_TASK_NAME, TASK_NAME, TaskScheduler, Trigger
from stayset.service import SettingsService
from support.fakes import FakeRunner
from support.jsonview import JsonView

pytestmark = pytest.mark.unit


class TestTaskScheduler:
    """Tests for TaskScheduler."""

    def scheduler(self, ctx: Context, paths: AppPaths) -> TaskScheduler:
        """Task scheduler over the fake runner."""
        return TaskScheduler(ctx, paths, paths.config)

    def test_command_runs_doctor_quietly_with_config(
        self, ctx: Context, paths: AppPaths
    ) -> None:
        """Command runs doctor quietly with config."""
        command = self.scheduler(ctx, paths).command()
        assert command[1:3] == ["-m", "stayset"]
        assert command[-2:] == ["doctor", "--quiet"]
        assert str(paths.config) in command
        assert str(paths.log) in command

    def test_install_logon(
        self, ctx: Context, paths: AppPaths, runner: FakeRunner
    ) -> None:
        """A logon task runs elevated at every sign-in."""
        message = self.scheduler(ctx, paths).install(Trigger.LOGON)
        args = self.created(runner)
        assert args[:4] == ["schtasks", "/Create", "/TN", TASK_NAME]
        assert args[args.index("/SC") + 1] == "ONLOGON"
        assert args[args.index("/RL") + 1] == "HIGHEST"
        assert "/ST" not in args
        assert message == "Doctor will run at every sign-in"

    def test_install_daily(
        self, ctx: Context, paths: AppPaths, runner: FakeRunner
    ) -> None:
        """A daily task runs at the given time, unelevated when asked."""
        message = self.scheduler(ctx, paths).install(
            Trigger.DAILY, "07:30", elevated=False
        )
        args = self.created(runner)
        assert args[args.index("/ST") + 1] == "07:30"
        assert args[-1] == "/F"
        assert args[args.index("/RL") + 1] == "LIMITED"
        assert message == "Doctor will run daily at 07:30"

    @pytest.mark.parametrize("at", ["7:30", "24:00", "12:60", "noon"])
    def test_rejects_bad_time(self, ctx: Context, paths: AppPaths, at: str) -> None:
        """Times that are not HH:MM are rejected."""
        with pytest.raises(ValueError, match="HH:MM"):
            self.scheduler(ctx, paths).install(Trigger.DAILY, at)

    @staticmethod
    def created(runner: FakeRunner) -> list[str]:
        """The single ``schtasks /Create`` call the runner received."""
        creates = [call for call in runner.calls if call[1] == "/Create"]
        assert len(creates) == 1, f"expected one /Create call, got {runner.calls}"
        return creates[0]

    def test_install_removes_legacy_task(
        self, ctx: Context, paths: AppPaths, runner: FakeRunner
    ) -> None:
        """Installing replaces a task left by a machine-settings release."""
        runner.tasks[LEGACY_TASK_NAME] = "old"
        self.scheduler(ctx, paths).install(Trigger.LOGON)
        assert LEGACY_TASK_NAME not in runner.tasks, (
            f"legacy task should be deleted, tasks are {sorted(runner.tasks)}"
        )
        assert TASK_NAME in runner.tasks

    def test_remove_removes_legacy_task(
        self, ctx: Context, paths: AppPaths, runner: FakeRunner
    ) -> None:
        """Removing also deletes a legacy task when only that one exists."""
        runner.tasks[LEGACY_TASK_NAME] = "old"
        self.scheduler(ctx, paths).remove()
        assert runner.tasks == {}, f"expected no tasks, got {runner.tasks}"

    def test_status_and_remove(
        self, ctx: Context, paths: AppPaths, runner: FakeRunner
    ) -> None:
        """Status reflects installation; removing a missing task does nothing."""
        scheduler = self.scheduler(ctx, paths)
        assert not scheduler.status().installed
        scheduler.remove()  # nothing to remove
        assert not any("/Delete" in call for call in runner.calls)
        scheduler.install(Trigger.LOGON)
        status = scheduler.status()
        assert status.installed
        assert "Ready" in JsonView.as_json(status.to_dict())["detail"]
        scheduler.remove()
        assert not scheduler.status().installed

    def test_failure(self, ctx: Context, paths: AppPaths, runner: FakeRunner) -> None:
        """A failing schtasks call raises BackendError."""
        runner.fail_next = CommandResult(1, "", "Access is denied.")
        with pytest.raises(BackendError, match="Access is denied"):
            self.scheduler(ctx, paths).install(Trigger.LOGON)

    def test_unsupported(self, ctx: Context, paths: AppPaths) -> None:
        """Without Task Scheduler, status explains and changes are refused."""
        scheduler = TaskScheduler(
            replace(ctx, capabilities=frozenset()), paths, paths.config
        )
        assert scheduler.status().detail == "Task Scheduler is not available here"
        with pytest.raises(UnsupportedError):
            scheduler.install(Trigger.LOGON)
        with pytest.raises(UnsupportedError):
            scheduler.remove()


class TestSettingsService:
    """Tests for SettingsService."""

    def test_set_and_view(self, service: SettingsService) -> None:
        """Setting a value makes it managed and shows its state and source."""
        service.set_desired("taskbar.alignment", "left")
        view = service.view("taskbar.alignment")
        assert view.managed
        assert view.desired == "left"
        assert view.source == "base"
        assert view.state == "drifted"
        assert service.paths.schema.exists()

    def test_set_for_machine(self, service: SettingsService) -> None:
        """Machine overrides win over shared values and can be unset."""
        service.set_desired("taskbar.alignment", "left")
        service.set_desired("taskbar.alignment", "center", machine=True)
        view = service.view("taskbar.alignment")
        assert (view.desired, view.source) == ("center", "machine TESTBOX")
        assert view.state == "compliant"  # Windows default is center
        assert service.unset(["taskbar.alignment"], machine=True) == [
            "taskbar.alignment"
        ]
        assert service.view("taskbar.alignment").desired == "left"

    def test_set_rejects_invalid_and_unknown(self, service: SettingsService) -> None:
        """Set rejects invalid and unknown."""
        with pytest.raises(InvalidValueError, match=r"taskbar\.alignment"):
            service.set_desired("taskbar.alignment", "right")
        with pytest.raises(UnknownSettingError):
            service.set_desired("taskbar.alignmen", "left")

    @pytest.mark.parametrize(
        ("setting_id", "text", "expected"),
        [
            ("edge.startup_boost", "off", False),
            ("taskbar.alignment", "LEFT", "left"),
            ("windows_update.defer_quality_days", "7", 7),
            ("windows_update.active_hours", "9-17", "9-17"),
            ("edge.sidebar", "null", None),
            ("edge.sidebar", "Remove", None),
        ],
    )
    def test_parse_value(
        self, service: SettingsService, setting_id: str, text: str, expected: object
    ) -> None:
        """Text values parse according to the setting's spec."""
        assert service.parse_value(setting_id, text) == expected

    def test_parse_value_uses_custom_validation(self, service: SettingsService) -> None:
        """Parse value uses custom validation."""
        with pytest.raises(InvalidValueError, match="differ"):
            service.parse_value("windows_update.active_hours", "9-9")

    def test_doctor_and_apply_now(self, service: SettingsService) -> None:
        """Doctor and apply now."""
        service.set_desired("taskbar.alignment", "left")
        assert service.doctor(fix=False).findings[0].status is Status.DRIFTED
        assert service.apply_now("taskbar.alignment").status is Status.FIXED
        assert service.view("taskbar.alignment").state == "compliant"
        with pytest.raises(ConfigurationError, match="no desired value"):
            service.apply_now("edge.sidebar")

    def test_init_recommended(self, service: SettingsService) -> None:
        """Init with recommendations writes them; a second init fails."""
        path = service.init(recommended=True)
        desired = service.resolve().desired
        assert path.exists()
        assert desired == service.recommendations()
        assert desired["explorer.show_file_extensions"] is True
        with pytest.raises(ConfigurationError):
            service.init()

    def test_capture_and_undo_history(
        self, service: SettingsService, ctx: Context
    ) -> None:
        """Capture and undo history."""
        setting = service.catalog().get("taskbar.alignment")
        setting.apply(ctx, "left")
        assert service.capture(["taskbar"]) == {"taskbar.alignment": "left"}
        assert service.resolve().desired == {"taskbar.alignment": "left"}
        assert service.capture(["nothing.here"]) == {}
        service.set_desired("explorer.show_hidden_files", value=True)
        service.doctor(fix=True)
        assert len(service.history()) == 1
        service.undo()
        assert service.view("explorer.show_hidden_files").state == "drifted"

    def test_validate_config(self, service: SettingsService) -> None:
        """Validation reports unknown ids and invalid values."""
        service.init()
        service.store.set_values({"edge.sidebr": True, "edge.startup_boost": "yes"})
        problems = service.validate_config()
        assert problems[0].startswith(
            "edge.sidebr: unknown setting (did you mean edge.sidebar"
        )
        assert problems[1].startswith("edge.startup_boost: expected true or false")
        service.store.set_values({"zzzz.qqqq": 1})
        assert "zzzz.qqqq: unknown setting" in service.validate_config()

    def test_validate_broken_config(self, service: SettingsService) -> None:
        """Validation reports a config that is not valid JSON."""
        service.store.path.parent.mkdir(parents=True)
        service.store.path.write_text("{oops")
        assert "not valid JSON" in service.validate_config()[0]

    def test_custom_settings_from_config(self, service: SettingsService) -> None:
        """Custom settings from config."""
        service.init()
        document = service.store.document()
        document["custom_settings"] = [
            {
                "id": "custom.thing",
                "title": "Thing",
                "type": "registry",
                "hive": "HKCU",
                "key": "Software\\X",
                "name": "Y",
                "value": {"type": "bool"},
            }
        ]
        service.store.path.write_text(json.dumps(document))
        service.set_desired("custom.thing", value=True)
        assert service.doctor(fix=True).findings[0].status is Status.FIXED
        assert (
            "custom.thing"
            in JsonView.as_json(service.schema())["properties"]["settings"][
                "properties"
            ]
        )

    def test_views_filter_and_states(
        self, service: SettingsService, ctx: Context
    ) -> None:
        """Views filter and states."""
        service.set_desired("edge.sidebar", value=False)
        assert [v.setting.id for v in service.views(managed_only=True)] == [
            "edge.sidebar"
        ]
        assert all(
            v.setting.info.category is Category.BROWSERS
            for v in service.views(category=Category.BROWSERS)
        )
        assert "edge.sidebar" in {v.setting.id for v in service.views("sidebar")}
        assert service.views("zzz-no-match") == []
        limited = SettingsService(
            service.paths, service.store.path, replace(ctx, capabilities=frozenset())
        )
        view = limited.view("edge.sidebar")
        assert view.state == "unavailable"
        assert "registry" in view.problem

    def test_view_state_invalid(self, service: SettingsService) -> None:
        """An invalid desired value shows as invalid."""
        service.init()
        service.store.set_values({"edge.sidebar": "nah"})
        assert service.view("edge.sidebar").state == "invalid"
        assert service.view("edge.sidebar").to_dict()["state"] == "invalid"

    def test_schedule(self, service: SettingsService, runner: FakeRunner) -> None:
        """Scheduling installs and removes the task."""
        assert service.schedule(Trigger.LOGON) == "Doctor will run at every sign-in"
        assert service.schedule_status().installed
        service.unschedule()
        assert not service.schedule_status().installed
        assert runner.tasks == {}

    def test_summary(self, service: SettingsService) -> None:
        """The summary reports host, rights, and config presence."""
        summary = service.summary()
        assert summary["hostname"] == "TESTBOX"
        assert summary["admin"] is True
        assert summary["config_exists"] is False


class TestRenderer:
    """Tests for Renderer."""

    def render(self) -> tuple[Renderer, io.StringIO]:
        """Return a plain-text renderer and its output buffer."""
        out = io.StringIO()
        return Renderer(out, Palette(color=False, unicode=True)), out

    def test_views_grouped_by_category(self, service: SettingsService) -> None:
        """Views grouped by category."""
        renderer, out = self.render()
        service.set_desired("taskbar.alignment", "left")
        renderer.views(
            service.views("taskbar alignment") + service.views("edge sidebar")
        )
        text = out.getvalue()
        assert text.index("BROWSERS") < text.index("EXPLORER")
        assert 'want: "left"   now: "center" (Windows default)' in text
        assert "2 settings · 1 managed · 1 drifted" in text

    def test_empty_views(self) -> None:
        """An empty listing says nothing matched."""
        renderer, out = self.render()
        renderer.views([])
        assert out.getvalue() == "No settings match.\n"

    def test_detail(self, service: SettingsService) -> None:
        """Detail shows the target, state, and restart hint."""
        renderer, out = self.render()
        renderer.detail(service.view("edge.sidebar"))
        text = out.getvalue()
        assert "HKLM\\SOFTWARE\\Policies\\Microsoft\\Edge\\HubsSidebarEnabled" in text
        assert "(unmanaged)" in text
        assert "not configured" in text
        assert "restart the affected apps" in text

    def test_report(self) -> None:
        """Reports list each finding with its state and message."""
        renderer, out = self.render()
        report = DoctorReport(
            "r",
            fix=False,
            findings=(
                Finding(
                    "a.a",
                    Status.COMPLIANT,
                    desired=True,
                    observed=Observation(value=True, present=True),
                ),
                Finding(
                    "a.b",
                    Status.DRIFTED,
                    desired="x",
                    observed=Observation(value=None, present=True, raw=9),
                ),
                Finding("a.c", Status.NEEDS_ADMIN, 1, message="elevate"),
            ),
        )
        renderer.report(report)
        text = out.getvalue()
        assert "✓ compliant" in text
        assert '"x" (now unrecognised raw value 9)' in text
        assert "— elevate" in text
        assert "Run `stayset doctor` to repair drift." in text
        assert "administrator rights" in text

    def test_report_quiet_and_restart(self) -> None:
        """Report quiet and restart."""
        renderer, out = self.render()
        report = DoctorReport(
            "r",
            fix=True,
            findings=(
                Finding("a.a", Status.COMPLIANT),
                Finding("a.b", Status.FIXED, desired=True, restart=Restart.EXPLORER),
                Finding("a.c", Status.FIXED, desired=True, restart=Restart.REBOOT),
            ),
        )
        renderer.report(report, quiet=True)
        text = out.getvalue()
        assert "a.a" not in text
        assert "To finish: restart Windows." in text

    def test_report_quiet_all_good_prints_nothing(self) -> None:
        """Report quiet all good prints nothing."""
        renderer, out = self.render()
        renderer.report(
            DoctorReport("r", fix=True, findings=(Finding("a.a", Status.COMPLIANT),)),
            quiet=True,
        )
        assert out.getvalue() == ""

    def test_report_empty(self) -> None:
        """An empty report says no settings are managed."""
        renderer, out = self.render()
        renderer.report(DoctorReport("r", fix=True))
        assert "no settings are managed" in out.getvalue()

    def test_history(self, service: SettingsService) -> None:
        """History lists runs, undo links, and restored values."""
        renderer, out = self.render()
        renderer.history([])
        service.set_desired("edge.sidebar", value=False)
        service.doctor(fix=True)
        service.undo()
        renderer.history(service.history())
        text = out.getvalue()
        assert "No changes recorded yet." in text
        assert "(undone)" in text
        assert "edge.sidebar -> restored" in text
        assert "edge.sidebar -> false" in text

    def test_ascii_palette(self) -> None:
        """The ASCII palette uses words; colour wraps text in ANSI codes."""
        palette = Palette(color=False, unicode=False)
        assert palette.state("compliant") == "ok compliant"
        assert palette.symbol("weird") == "?"
        assert Palette(color=True, unicode=True).paint("x", "31") == "\033[31mx\033[0m"


class TestCliParser:
    """Tests for CliParser."""

    @pytest.mark.parametrize(
        ("argv", "command"),
        [
            ([], "status"),
            (["list"], "list"),
            (["doctor", "--check", "edge.*"], "doctor"),
            (["set", "a.b", "1", "--machine", "--apply"], "set"),
            (["config", "validate"], "config"),
            (
                ["schedule", "install", "--trigger", "daily", "--at", "08:00"],
                "schedule",
            ),
            (["ui", "--install-shortcut"], "ui"),
            (["gui"], "gui"),
            (["helper", "--pipe", "p", "--key", "00"], "helper"),
        ],
    )
    def test_commands(self, argv: list[str], command: str) -> None:
        """Each argument list selects its subcommand."""
        assert CliParser().parse(argv).command_name == command

    def test_post_processing(self) -> None:
        """Global options and enums are converted to typed values."""
        invocation = CliParser().parse(
            ["--log-level", "DEBUG", "list", "--category", "security"]
        )
        assert invocation.log_level == 10
        assert invocation.command == ListCommand(category=Category.SECURITY)
        schedule = CliParser().parse(["schedule", "install"]).command
        assert schedule == ScheduleCommand(ScheduleAction.INSTALL, Trigger.LOGON)
        assert CliParser().parse(["--config", "x.json", "status"]).config == Path(
            "x.json"
        )

    def test_subcommand_options_are_typed(self) -> None:
        """Subcommand options are typed."""
        command = CliParser().parse(["set", "a.b", "1", "--machine", "--apply"]).command
        assert command == SetCommand("a.b", "1", machine=True, apply=True)
        command = CliParser().parse(["doctor", "--check", "edge.*"]).command
        assert command == DoctorCommand(("edge.*",), check=True)
        command = CliParser().parse(["config", "validate"]).command
        assert command == ConfigCommand(ConfigAction.VALIDATE)

    @pytest.mark.parametrize(
        "argv", [["nope"], ["config"], ["list", "--category", "x"], ["set", "a.b"]]
    )
    def test_usage_errors_exit_2(self, argv: list[str]) -> None:
        """Usage errors exit 2."""
        with pytest.raises(SystemExit) as excinfo:
            CliParser().parse(argv)
        assert excinfo.value.code == 2
