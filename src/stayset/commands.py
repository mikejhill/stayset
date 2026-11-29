"""Executes typed CLI commands against the service."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar, Final

from stayset.cleanup.jobs import PlanOptions
from stayset.cleanup.model import Confirmation, Plan
from stayset.cleanup.service import Consent
from stayset.exceptions import AppError, UnsupportedError
from stayset.invocation import (
    BackupCommand,
    CaptureCommand,
    CleanupAction,
    CleanupCommand,
    Command,
    ConfigAction,
    ConfigCommand,
    DoctorCommand,
    GetCommand,
    HelperCommand,
    HistoryCommand,
    InitCommand,
    ListCommand,
    PresetAction,
    PresetCommand,
    ScheduleAction,
    ScheduleCommand,
    SetCommand,
    ShellAction,
    ShellCommand,
    ShowCommand,
    StatusCommand,
    UiCommand,
    UndoCommand,
    UnsetCommand,
    VerifyCommand,
)
from stayset.models import Status
from stayset.render import Renderer
from stayset.service import SettingsService
from stayset.shell.manager import ShellFilter

logger = logging.getLogger(__name__)

EXIT_OK: Final = 0
EXIT_ERROR: Final = 1
EXIT_PROBLEMS: Final = 3
EXIT_INTERRUPTED: Final = 130


class Unavailable:
    """Launchers for an environment that has none (tests, embedding)."""

    @staticmethod
    def elevate(arguments: list[str]) -> bool:
        """Refuse to elevate.

        Raises:
            UnsupportedError: Always.
        """
        raise UnsupportedError(f"Cannot elevate here: {' '.join(arguments)}")

    @staticmethod
    def open_app(command: UiCommand) -> int:
        """Refuse to open a window.

        Raises:
            UnsupportedError: Always.
        """
        del command
        raise UnsupportedError("The app window is not available here")


@dataclass(frozen=True, slots=True)
class Launchers:
    """Process-level effects the composition root supplies.

    Attributes:
        elevate: Starts ``stayset <arguments>`` with administrator rights.
        open_app: Runs the app window until it closes; returns its exit code.
    """

    elevate: Callable[[list[str]], bool] = Unavailable.elevate
    open_app: Callable[[UiCommand], int] = Unavailable.open_app


class CommandDispatcher:
    """Runs each typed subcommand against the service; handlers return exit codes."""

    COMMANDS: ClassVar[tuple[str, ...]] = (
        "backup",
        "capture",
        "cleanup",
        "config",
        "doctor",
        "get",
        "history",
        "init",
        "list",
        "preset",
        "schedule",
        "set",
        "shell",
        "show",
        "status",
        "ui",
        "gui",
        "helper",
        "undo",
        "unset",
        "verify",
    )

    def __init__(
        self,
        service: SettingsService,
        renderer: Renderer,
        ask: Callable[[str], str] | None = None,
        launchers: Launchers | None = None,
    ) -> None:
        self._service = service
        self._out = renderer
        self._ask = ask
        self._launch = launchers or Launchers()

    @property
    def commands(self) -> list[str]:
        """Every command name."""
        return sorted(self.COMMANDS)

    def dispatch(self, command: Command) -> int:
        """Run the selected command.

        Raises:
            AppError: For user-facing failures (the entry point reports them).
        """
        return command.run(self)

    # Handlers

    def handle_status(self, command: StatusCommand) -> int:  # noqa: ARG002 - no options
        """Print the header and per-state counts for managed settings."""
        views = self._service.views(managed_only=True)
        counts = Counter(view.state for view in views)
        self._out.summary(self._service.summary(), dict(counts))
        return EXIT_OK

    def handle_list(self, command: ListCommand) -> int:
        """List settings, optionally filtered, as a table or JSON."""
        views = self._service.views(
            command.search, command.category, managed_only=command.managed
        )
        if command.json:
            self._out.json([view.to_dict() for view in views])
        else:
            self._out.views(views)
        return EXIT_OK

    def handle_show(self, command: ShowCommand) -> int:
        """Show one setting in detail."""
        view = self._service.view(command.setting_id)
        if command.json:
            self._out.json(view.to_dict())
        else:
            self._out.detail(view)
        return EXIT_OK

    def handle_get(self, command: GetCommand) -> int:
        """Print a setting's current value."""
        view = self._service.view(command.setting_id)
        if view.observation is None:
            raise AppError(f"{command.setting_id}: {view.problem}")
        self._out.line(self._out.value(view.observation.value))
        return EXIT_OK

    def handle_set(self, command: SetCommand) -> int:
        """Record a desired value in the config."""
        value = self._service.parse_value(command.setting_id, command.value)
        self._service.set_desired(command.setting_id, value, machine=command.machine)
        scope = " for this machine" if command.machine else ""
        self._out.line(f"{command.setting_id} = {self._out.value(value)}{scope}")
        if not command.apply:
            self._out.line("Run `stayset doctor` to apply.")
            return EXIT_OK
        finding = self._service.apply_now(command.setting_id)
        self._out.line(self._out.finding(finding, len(command.setting_id)))
        return EXIT_PROBLEMS if finding.status.is_problem else EXIT_OK

    def handle_unset(self, command: UnsetCommand) -> int:
        """Stop managing the given settings."""
        removed = self._service.unset(command.setting_ids, machine=command.machine)
        for setting_id in command.setting_ids:
            verb = "no longer managed" if setting_id in removed else "was not managed"
            self._out.line(f"{setting_id}: {verb}")
        return EXIT_OK

    def handle_capture(self, command: CaptureCommand) -> int:
        """Copy current machine values into the config."""
        captured = self._service.capture(
            command.only,
            include_defaults=command.include_defaults,
            machine=command.machine,
        )
        for setting_id, value in sorted(captured.items()):
            self._out.line(f"{setting_id} = {self._out.value(value)}")
        self._out.line(f"Captured {len(captured)} setting(s).")
        return EXIT_OK

    def handle_doctor(self, command: DoctorCommand) -> int:
        """Run the doctor, optionally relaunching elevated."""
        if command.elevate:
            arguments = ["doctor", *command.only]
            if command.check:
                arguments.append("--check")
            if not self._launch.elevate(arguments):
                raise AppError("Elevation was cancelled")
            self._out.line("Started an elevated doctor in a new window.")
            return EXIT_OK
        report = self._service.doctor(fix=not command.check, only=command.only)
        if command.json:
            self._out.json(report.to_dict())
        else:
            self._out.report(report, quiet=command.quiet)
        return EXIT_OK if report.healthy else EXIT_PROBLEMS

    def handle_history(self, command: HistoryCommand) -> int:
        """List past doctor runs."""
        runs = self._service.history()
        if command.json:
            self._out.json([run.to_dict() for run in runs])
        else:
            self._out.history(runs)
        return EXIT_OK

    def handle_undo(self, command: UndoCommand) -> int:
        """Undo a doctor run."""
        report = self._service.undo(command.run_id)
        if command.json:
            self._out.json(report.to_dict())
        else:
            self._out.report(report)
        failed = any(f.status is not Status.FIXED for f in report.findings)
        return EXIT_PROBLEMS if failed else EXIT_OK

    def handle_init(self, command: InitCommand) -> int:
        """Create the config file."""
        path = self._service.init(recommended=command.recommended)
        count = len(self._service.resolve().desired)
        self._out.line(f"Created {path} with {count} setting(s).")
        self._out.line("Next: `stayset doctor --check` to preview changes.")
        return EXIT_OK

    def handle_config(self, command: ConfigCommand) -> int:
        """Run a config action: path, edit, validate, or schema."""
        action = command.action
        if action is ConfigAction.PATH:
            self._out.line(str(self._service.store.path))
            return EXIT_OK
        if action is ConfigAction.SCHEMA:
            self._service.write_schema()
            self._out.json(self._service.schema())
            return EXIT_OK
        if action is ConfigAction.EDIT:
            self._out.line(f"Opened {self._service.open_config()}")
            return EXIT_OK
        if action is ConfigAction.SHOW:
            resolved = self._service.resolve()
            self._out.json(
                {
                    "files": [str(p) for p in resolved.files],
                    "settings": resolved.desired,
                    "sources": resolved.sources,
                }
            )
            return EXIT_OK
        problems = self._service.validate_config()
        for problem in problems:
            self._out.line(f"{self._out.symbol('drifted')} {problem}")
        if problems:
            return EXIT_PROBLEMS
        self._out.line(
            f"{self._out.symbol('compliant')} {self._service.store.path} is valid"
        )
        return EXIT_OK

    def handle_schedule(self, command: ScheduleCommand) -> int:
        """Install, remove, or report the scheduled task."""
        action = command.action
        if action is ScheduleAction.INSTALL:
            self._out.line(self._service.schedule(command.trigger, command.at))
        elif action is ScheduleAction.REMOVE:
            self._service.unschedule()
            self._out.line("Scheduled task removed.")
        else:
            status = self._service.schedule_status()
            self._out.line("installed" if status.installed else "not installed")
            if status.detail and status.installed:
                self._out.line(status.detail)
        return EXIT_OK

    def handle_preset(self, command: PresetCommand) -> int:
        """List, show, or add a preset."""
        if command.action is PresetAction.LIST:
            presets = self._service.presets()
            if command.json:
                self._out.json(presets)
            else:
                self._out.presets(presets)
            return EXIT_OK
        name = command.name or ""
        if command.action is PresetAction.SHOW:
            preset = self._service.preset(name)
            if command.json:
                self._out.json(preset)
            else:
                self._out.preset(preset)
            return EXIT_OK
        values = self._service.add_preset(name, machine=command.machine)
        scope = " for this machine" if command.machine else ""
        self._out.line(f"Added {len(values)} value(s) from {name}{scope}.")
        self._out.preset_notes(self._service.preset(name))
        if not command.apply:
            self._out.line("Next: `stayset doctor --check` to preview the changes.")
            return EXIT_OK
        report = self._service.doctor(fix=True, only=sorted(values))
        self._out.report(report)
        return EXIT_OK if report.healthy else EXIT_PROBLEMS

    def handle_cleanup(self, command: CleanupCommand) -> int:
        """Preview, run, restore, purge, list apps, or uninstall."""
        handlers = {
            CleanupAction.JOBS: self._jobs,
            CleanupAction.RUNS: self._runs,
            CleanupAction.RESTORE: self._restore,
            CleanupAction.PURGE: self._purge,
            CleanupAction.APPS: self._apps,
            CleanupAction.UNINSTALL: self._uninstall,
        }
        return handlers.get(command.action, self._clean)(command)

    def _jobs(self, command: CleanupCommand) -> int:
        """List the clean-up jobs."""
        jobs = [job.to_dict() for job in self._service.cleanup_jobs()]
        if command.json:
            self._out.json(jobs)
        else:
            self._out.cleanup_jobs(jobs)
        return EXIT_OK

    def _runs(self, command: CleanupCommand) -> int:
        """List past runs."""
        runs = self._service.cleanup_runs()
        if command.json:
            self._out.json(runs)
        else:
            self._out.cleanup_runs(runs)
        return EXIT_OK

    def _restore(self, command: CleanupCommand) -> int:
        """Restore a run's quarantined files."""
        problems = self._service.cleanup_restore(command.targets[0])
        for problem in problems:
            self._out.line(f"! {problem}")
        self._out.line(f"Restored run {command.targets[0]}.")
        return EXIT_PROBLEMS if problems else EXIT_OK

    def _purge(self, command: CleanupCommand) -> int:
        """Delete old quarantined runs."""
        purged = self._service.cleanup_purge(command.older_than_days)
        self._out.line(f"Purged {len(purged)} quarantined run(s).")
        return EXIT_OK

    def _clean(self, command: CleanupCommand) -> int:
        """Preview or run file and tool jobs."""
        jobs, options = (
            list(command.targets),
            PlanOptions(min_age_days=command.min_age_days, delete=command.delete),
        )
        if command.profile is not None:
            jobs, options = self._service.cleanup_profile(command.profile)
            options = PlanOptions(
                command.min_age_days
                if command.min_age_days is not None
                else options.min_age_days,
                options.delete or command.delete,
            )
        if not jobs:
            raise AppError("Name jobs (see `stayset cleanup jobs`) or use --profile")
        plans = self._service.cleanup_plan(jobs, options)
        if command.action is CleanupAction.PREVIEW:
            if command.json:
                self._out.json([plan.to_dict() for plan in plans])
            else:
                self._out.cleanup_plans(plans)
            return EXIT_OK
        consent = Consent(command.yes, frozenset(command.confirm), command.unattended)
        consent = self._prompt(plans, consent)
        reports = self._service.cleanup_run(jobs, options, consent)
        if command.json:
            self._out.json([report.to_dict() for report in reports])
        else:
            self._out.cleanup_reports(reports)
        return EXIT_OK if all(r.healthy for r in reports) else EXIT_PROBLEMS

    def _apps(self, command: CleanupCommand) -> int:
        """List installed apps."""
        words = " ".join(command.targets).lower().split()
        apps = [
            app
            for app in self._service.apps()
            if (command.include_protected or not app.protected)
            and all(w in f"{app.name} {app.publisher}".lower() for w in words)
        ]
        if command.json:
            self._out.json([app.to_dict() for app in apps])
        else:
            self._out.cleanup_apps(apps)
        return EXIT_OK

    def _uninstall(self, command: CleanupCommand) -> int:
        """Preview, then uninstall after a typed plan id."""
        plan = self._service.uninstall_plan(command.targets)
        consent = self._prompt([plan], Consent(plan_ids=frozenset(command.confirm)))
        if plan.items and plan.plan_id not in consent.plan_ids:
            self._out.cleanup_plans([plan])
            self._out.line(f"Run again with --confirm {plan.plan_id} to uninstall.")
            return EXIT_PROBLEMS
        report = self._service.uninstall(
            command.targets, consent, restore_point=not command.no_restore_point
        )
        if command.json:
            self._out.json(report.to_dict())
        else:
            self._out.cleanup_reports([report])
        return EXIT_OK if report.healthy else EXIT_PROBLEMS

    def _prompt(self, plans: list[Plan], consent: Consent) -> Consent:
        """Ask on an interactive terminal for plans the flags do not cover."""
        if self._ask is None or consent.unattended:
            return consent
        ids = set(consent.plan_ids)
        yes = consent.yes
        for plan in plans:
            if not plan.items or consent.allows(plan):
                continue
            self._out.cleanup_plans([plan])
            if plan.confirmation is Confirmation.TYPED or plan.job.id == "uninstall":
                answer = self._ask(
                    f"Type {plan.plan_id} to continue (anything else stops): "
                )
                if answer.strip() == plan.plan_id:
                    ids.add(plan.plan_id)
            elif self._ask("Run this plan? [y/N] ").strip().lower() in {"y", "yes"}:
                ids.add(plan.plan_id)
        return Consent(yes, frozenset(ids), consent.unattended)

    def handle_backup(self, command: BackupCommand) -> int:
        """Back up the keys, packages, and files the next run would change."""
        result = self._service.backup(
            command.only,
            to=command.to,
            name=command.name,
            include_all=command.include_all,
        )
        if command.json:
            self._out.json(result.to_dict())
        else:
            self._out.backup(result)
        return EXIT_OK

    def handle_verify(self, command: VerifyCommand) -> int:
        """Check compliance plus process and service state."""
        report = self._service.verify(command.only, preset=command.preset)
        if command.json:
            self._out.json(report.to_dict())
        else:
            self._out.verify(report)
        return EXIT_OK if report.healthy else EXIT_PROBLEMS

    def handle_shell(self, command: ShellCommand) -> int:
        """List, show, toggle shell entries, or restart Explorer."""
        action = command.action
        if action is ShellAction.LIST:
            filters = ShellFilter(
                command.search, command.kind, command.scope, command.status, command.app
            )
            rows = self._service.shell_entries(
                filters, deep=command.deep, signatures=command.signatures
            )
            if command.json:
                self._out.json(rows)
            else:
                self._out.shell_entries(rows)
            return EXIT_OK
        if action is ShellAction.SHOW:
            row = self._service.shell_entry(command.patterns[0], deep=command.deep)
            if command.json:
                self._out.json(row)
            else:
                self._out.shell_entry(row)
            return EXIT_OK
        if action is ShellAction.RESTART_EXPLORER:
            outcome = self._service.restart_explorer()
            self._out.line(self._out.action(outcome))
            return EXIT_PROBLEMS if outcome.status.value == "failed" else EXIT_OK
        value = "disabled" if action is ShellAction.DISABLE else "enabled"
        ids = self._service.shell_set(
            command.patterns, value, machine=command.machine, deep=command.deep
        )
        for setting_id in ids:
            self._out.line(f"{setting_id} = {self._out.value(value)}")
        if not command.apply:
            self._out.line("Run `stayset doctor` to apply.")
            return EXIT_OK
        report = self._service.doctor(fix=True, only=ids)
        self._out.report(report)
        return EXIT_OK if report.healthy else EXIT_PROBLEMS

    def handle_ui(self, command: UiCommand) -> int:
        """Open the native app window (or manage its Start-menu shortcut)."""
        if command.install_shortcut:
            path = self._service.shortcut_install()
            self._out.line(f"Added Stayset to the Start menu: {path}")
            return EXIT_OK
        if command.remove_shortcut:
            removed = self._service.shortcut_remove()
            self._out.line("Removed the shortcut." if removed else "No shortcut found.")
            return EXIT_OK
        return self._launch.open_app(command)

    def handle_helper(self, command: HelperCommand) -> int:
        """Serve the app's administrator requests until it disconnects."""
        from stayset.elevation import HelperProcess  # noqa: PLC0415 - helper only

        return HelperProcess(self._service).serve(
            command.pipe, bytes.fromhex(command.key)
        )
