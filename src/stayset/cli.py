"""Command-line argument parsing (no business logic)."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from stayset import __version__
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
    Invocation,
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
from stayset.models import Category
from stayset.scheduler import Trigger
from stayset.shell.model import ShellKind, ShellScope

LOG_LEVELS: Final = ("DEBUG", "INFO", "WARNING", "ERROR")

EPILOG: Final = """\
examples:
  stayset init --recommended     start from recommended values
  stayset list edge              browse Edge settings
  stayset set taskbar.alignment left
  stayset preset show copilot-plus-ai-off
  stayset doctor --check         report drift without changing anything
  stayset doctor                 repair drift
  stayset undo                   revert the last repair
  stayset ui                     open the app window
"""


type _SubParsers = argparse._SubParsersAction[argparse.ArgumentParser]


class CliParser:
    """Parses the command line into a typed :class:`Invocation`."""

    def __init__(self) -> None:
        self._parser = self._build()

    @property
    def parser(self) -> argparse.ArgumentParser:
        """The underlying parser (for help output)."""
        return self._parser

    def parse(self, argv: Sequence[str] | None = None) -> Invocation:
        """Parse arguments into typed settings; usage errors exit with code 2."""
        args = self._parser.parse_args(argv)
        name = str(args.command or "status")
        return Invocation(
            command=self._command(name, args),
            command_name=name,
            config=args.config,
            backend=str(args.backend),
            log_level=int(getattr(logging, str(args.log_level))),
            log_file=args.log_file,
            no_color=bool(args.no_color),
        )

    # Namespace conversion

    def _command(self, name: str, args: argparse.Namespace) -> Command:
        """Convert the subcommand's arguments into its settings dataclass."""
        builders: dict[str, Callable[[argparse.Namespace], Command]] = {
            "status": lambda _: StatusCommand(),
            "list": self._list,
            "show": lambda a: ShowCommand(str(a.id), json=bool(a.json)),
            "get": lambda a: GetCommand(str(a.id)),
            "set": self._set,
            "unset": lambda a: UnsetCommand(
                tuple(map(str, a.ids)), machine=bool(a.machine)
            ),
            "capture": self._capture,
            "doctor": self._doctor,
            "history": lambda a: HistoryCommand(json=bool(a.json)),
            "undo": lambda a: UndoCommand(
                None if a.run is None else str(a.run), json=bool(a.json)
            ),
            "init": lambda a: InitCommand(recommended=bool(a.recommended)),
            "config": lambda a: ConfigCommand(ConfigAction(a.config_command)),
            "schedule": self._schedule,
            "preset": self._preset,
            "shell": self._shell,
            "cleanup": self._cleanup,
            "backup": lambda a: BackupCommand(
                tuple(map(str, a.only)),
                None if a.to is None else str(a.to),
                str(a.name),
                include_all=bool(a.all),
                json=bool(a.json),
            ),
            "verify": lambda a: VerifyCommand(
                tuple(map(str, a.only)),
                None if a.preset is None else str(a.preset),
                json=bool(a.json),
            ),
            "ui": self._ui,
            "gui": self._ui,
            "helper": lambda a: HelperCommand(str(a.pipe), str(a.key)),
        }
        return builders[name](args)

    @staticmethod
    def _ui(args: argparse.Namespace) -> UiCommand:
        """Build ``ui``, keeping global options for the elevated helper."""
        global_args: list[str] = []
        if args.config is not None:
            global_args += ["--config", str(Path(args.config).resolve())]
        if str(args.backend) != "native":
            global_args += ["--backend", str(args.backend)]
        return UiCommand(
            install_shortcut=bool(args.install_shortcut),
            remove_shortcut=bool(args.remove_shortcut),
            global_args=tuple(global_args),
        )

    @staticmethod
    def _list(args: argparse.Namespace) -> ListCommand:
        """Build ``list`` settings."""
        return ListCommand(
            None if args.search is None else str(args.search),
            None if args.category is None else Category(args.category),
            managed=bool(args.managed),
            json=bool(args.json),
        )

    @staticmethod
    def _set(args: argparse.Namespace) -> SetCommand:
        """Build ``set`` settings."""
        return SetCommand(
            str(args.id),
            str(args.value),
            machine=bool(args.machine),
            apply=bool(args.apply),
        )

    @staticmethod
    def _capture(args: argparse.Namespace) -> CaptureCommand:
        """Build ``capture`` settings."""
        return CaptureCommand(
            tuple(map(str, args.only)),
            include_defaults=bool(args.include_defaults),
            machine=bool(args.machine),
        )

    @staticmethod
    def _doctor(args: argparse.Namespace) -> DoctorCommand:
        """Build ``doctor`` settings."""
        return DoctorCommand(
            tuple(map(str, args.only)),
            check=bool(args.check),
            json=bool(args.json),
            quiet=bool(args.quiet),
            elevate=bool(args.elevate),
        )

    @staticmethod
    def _preset(args: argparse.Namespace) -> PresetCommand:
        """Build ``preset`` settings."""
        action = PresetAction(args.preset_command)
        name = getattr(args, "name", None)
        return PresetCommand(
            action,
            None if name is None else str(name),
            machine=bool(getattr(args, "machine", False)),
            apply=bool(getattr(args, "apply", False)),
            json=bool(getattr(args, "json", False)),
        )

    @staticmethod
    def _schedule(args: argparse.Namespace) -> ScheduleCommand:
        """Build ``schedule`` settings."""
        action = ScheduleAction(args.schedule_command)
        if action is not ScheduleAction.INSTALL:
            return ScheduleCommand(action)
        return ScheduleCommand(action, Trigger(args.trigger), str(args.at))

    # Parser definition

    def _build(self) -> argparse.ArgumentParser:
        """Build the top-level parser and every subcommand."""
        parser = argparse.ArgumentParser(
            prog="stayset",
            description=(
                "Stayset: Windows settings that stay set. Desired values live in "
                "one JSON file; `doctor` checks for drift, repairs it, and can "
                "undo every change. Nothing is sent over the network."
            ),
            epilog=EPILOG,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        parser.add_argument("--version", action="version", version=__version__)
        parser.add_argument(
            "--config",
            type=Path,
            help="config file (default: ~/.config/stayset/config.json)",
        )
        parser.add_argument(
            "--backend",
            default="native",
            help="'native', or 'sandbox:PATH' to try safely (default: %(default)s)",
        )
        parser.add_argument(
            "--log-level",
            choices=LOG_LEVELS,
            default="WARNING",
            help="diagnostic detail on stderr (default: %(default)s)",
        )
        parser.add_argument("--log-file", type=Path, help="also log to this file")
        parser.add_argument(
            "--no-color", action="store_true", help="disable coloured output"
        )
        commands = parser.add_subparsers(dest="command", metavar="COMMAND")
        self._add_browse(commands)
        self._add_edit(commands)
        self._add_doctor(commands)
        self._add_config(commands)
        self._add_schedule(commands)
        self._add_preset(commands)
        self._add_shell(commands)
        self._add_safety(commands)
        self._add_cleanup(commands)
        ui = commands.add_parser(
            "ui", aliases=["gui"], help="open the Stayset app window"
        )
        ui.add_argument(
            "--install-shortcut",
            action="store_true",
            help="add Stayset to the Start menu, then exit",
        )
        ui.add_argument(
            "--remove-shortcut",
            action="store_true",
            help="remove the Start-menu shortcut, then exit",
        )
        helper = commands.add_parser("helper")  # hidden: started by the app
        helper.add_argument("--pipe", required=True)
        helper.add_argument("--key", required=True)
        commands.add_parser("status", help="summary of this machine (default)")
        return parser

    @staticmethod
    def _add_browse(commands: _SubParsers) -> None:
        """Add the list and show subcommands."""
        listing = commands.add_parser("list", help="browse settings")
        listing.add_argument("search", nargs="?", help="filter by words")
        listing.add_argument(
            "--category", choices=[c.value for c in Category], help="filter by area"
        )
        listing.add_argument(
            "--managed", action="store_true", help="only settings in the config"
        )
        listing.add_argument("--json", action="store_true", help="JSON output")
        show = commands.add_parser("show", help="everything about one setting")
        show.add_argument("id")
        show.add_argument("--json", action="store_true", help="JSON output")
        get = commands.add_parser("get", help="print a setting's current value")
        get.add_argument("id")

    @staticmethod
    def _add_edit(commands: _SubParsers) -> None:
        """Add the get, set, unset, and capture subcommands."""
        setter = commands.add_parser(
            "set", help="choose a value (use 'null' to require it be removed)"
        )
        setter.add_argument("id")
        setter.add_argument("value")
        setter.add_argument(
            "--machine", action="store_true", help="only for this machine"
        )
        setter.add_argument("--apply", action="store_true", help="apply immediately")
        unset = commands.add_parser("unset", help="stop managing settings")
        unset.add_argument("ids", nargs="+")
        unset.add_argument(
            "--machine", action="store_true", help="remove the machine override"
        )
        capture = commands.add_parser(
            "capture", help="copy this machine's current values into the config"
        )
        capture.add_argument("only", nargs="*", help="ids or patterns (edge.*)")
        capture.add_argument(
            "--include-defaults",
            action="store_true",
            help="also capture values sitting at a Windows default",
        )
        capture.add_argument(
            "--machine", action="store_true", help="store as machine overrides"
        )

    @staticmethod
    def _add_doctor(commands: _SubParsers) -> None:
        """Add the doctor, history, and undo subcommands."""
        doctor = commands.add_parser(
            "doctor", help="check and repair settings to match the config"
        )
        doctor.add_argument("only", nargs="*", help="ids or patterns (edge.*)")
        doctor.add_argument(
            "--check", action="store_true", help="report only; change nothing"
        )
        doctor.add_argument("--json", action="store_true", help="JSON output")
        doctor.add_argument("--quiet", action="store_true", help="print only problems")
        doctor.add_argument(
            "--elevate",
            action="store_true",
            help="re-run with administrator rights (UAC prompt)",
        )
        history = commands.add_parser("history", help="past changes")
        history.add_argument("--json", action="store_true", help="JSON output")
        undo = commands.add_parser("undo", help="revert a run (default: the last)")
        undo.add_argument("run", nargs="?", help="run id from `history`")
        undo.add_argument("--json", action="store_true", help="JSON output")

    @staticmethod
    def _add_config(commands: _SubParsers) -> None:
        """Add the init and config subcommands."""
        init = commands.add_parser("init", help="create the config file")
        init.add_argument(
            "--recommended",
            action="store_true",
            help="start with recommended values",
        )
        config = commands.add_parser("config", help="config file tools")
        sub = config.add_subparsers(dest="config_command", metavar="ACTION")
        sub.required = True
        sub.add_parser("path", help="print the config file path")
        sub.add_parser("validate", help="check the config for mistakes")
        sub.add_parser("schema", help="print (and refresh) the JSON Schema")
        sub.add_parser("show", help="print the effective settings for this machine")
        sub.add_parser("edit", help="open the config file in its default editor")

    @staticmethod
    def _add_cleanup(commands: _SubParsers) -> None:
        """Add the cleanup subcommand and its actions."""
        cleanup = commands.add_parser(
            "cleanup", help="preview and run clean-ups and bulk uninstalls"
        )
        sub = cleanup.add_subparsers(dest="cleanup_command", metavar="ACTION")
        sub.required = True
        jobs = sub.add_parser("jobs", help="list the clean-up jobs")
        jobs.add_argument("--json", action="store_true", help="JSON output")
        for name, text in (
            ("preview", "show what jobs would remove"),
            ("run", "run jobs"),
        ):
            action = sub.add_parser(name, help=text)
            action.add_argument(
                "targets", nargs="*", help="job ids (see `cleanup jobs`)"
            )
            action.add_argument(
                "--profile", help="jobs and options from a config profile"
            )
            action.add_argument(
                "--min-age-days", type=int, help="override age thresholds"
            )
            action.add_argument(
                "--delete",
                action="store_true",
                help="delete permanently instead of quarantining (irreversible)",
            )
            action.add_argument("--json", action="store_true", help="JSON output")
            if name == "run":
                action.add_argument(
                    "--yes", action="store_true", help="confirm simple plans"
                )
                action.add_argument(
                    "--confirm",
                    action="append",
                    default=[],
                    help="plan id shown by preview, for irreversible or large plans",
                )
                action.add_argument(
                    "--unattended",
                    action="store_true",
                    help="scheduled run: skip plans that need a typed confirmation",
                )
        runs = sub.add_parser("runs", help="past clean-up runs")
        runs.add_argument("--json", action="store_true", help="JSON output")
        restore = sub.add_parser("restore", help="put a run's quarantined files back")
        restore.add_argument(
            "targets", nargs=1, metavar="run", help="run id from `cleanup runs`"
        )
        purge = sub.add_parser("purge", help="delete old quarantined files")
        purge.add_argument(
            "--older-than-days", type=int, default=7, help="age (default: 7)"
        )
        apps = sub.add_parser("apps", help="installed apps for bulk uninstall")
        apps.add_argument(
            "targets", nargs="*", metavar="search", help="filter by words"
        )
        apps.add_argument(
            "--include-protected", action="store_true", help="also list protected apps"
        )
        apps.add_argument("--json", action="store_true", help="JSON output")
        uninstall = sub.add_parser(
            "uninstall", help="uninstall apps (restore point first)"
        )
        uninstall.add_argument("targets", nargs="+", metavar="app", help="app ids")
        uninstall.add_argument(
            "--confirm", action="append", default=[], help="plan id shown without it"
        )
        uninstall.add_argument(
            "--no-restore-point",
            action="store_true",
            help="skip the System Restore point (not recommended)",
        )
        uninstall.add_argument("--json", action="store_true", help="JSON output")

    @staticmethod
    def _cleanup(args: argparse.Namespace) -> CleanupCommand:
        """Build ``cleanup`` settings."""
        values = vars(args)
        flags = {
            name: bool(values.get(name))
            for name in (
                "delete",
                "yes",
                "unattended",
                "include_protected",
                "no_restore_point",
                "json",
            )
        }
        age = values.get("min_age_days")
        profile = values.get("profile")
        return CleanupCommand(
            CleanupAction(args.cleanup_command),
            tuple(str(t) for t in values.get("targets") or []),
            None if profile is None else str(profile),
            age if isinstance(age, int) else None,
            confirm=tuple(str(c) for c in values.get("confirm") or []),
            older_than_days=int(values.get("older_than_days") or 7),
            **flags,
        )

    @staticmethod
    def _add_safety(commands: _SubParsers) -> None:
        """Add the backup and verify subcommands."""
        backup = commands.add_parser(
            "backup", help="save what the next doctor run would change"
        )
        backup.add_argument("only", nargs="*", help="ids or patterns (edge.*)")
        backup.add_argument("--to", help="folder to create (default: dated folder)")
        backup.add_argument(
            "--name", default="stayset", help="label in the folder name"
        )
        backup.add_argument(
            "--all", action="store_true", help="every managed setting, not only drift"
        )
        backup.add_argument("--json", action="store_true", help="JSON output")
        verify = commands.add_parser(
            "verify", help="check compliance, processes, and services after a change"
        )
        verify.add_argument("only", nargs="*", help="ids or patterns (edge.*)")
        verify.add_argument("--preset", help="also run a preset's checks")
        verify.add_argument("--json", action="store_true", help="JSON output")

    @staticmethod
    def _add_shell(commands: _SubParsers) -> None:
        """Add the shell subcommand and its actions."""
        shell = commands.add_parser(
            "shell", help="context-menu items and other shell extensions"
        )
        sub = shell.add_subparsers(dest="shell_command", metavar="ACTION")
        sub.required = True
        listing = sub.add_parser("list", help="list shell entries")
        listing.add_argument("search", nargs="?", default="", help="filter by words")
        listing.add_argument(
            "--kind", choices=[k.value for k in ShellKind], help="filter by kind"
        )
        listing.add_argument(
            "--scope", choices=[s.value for s in ShellScope], help="filter by scope"
        )
        listing.add_argument(
            "--status",
            choices=["enabled", "disabled", "read-only"],
            help="filter by status",
        )
        listing.add_argument("--app", default="", help="filter by owning app")
        listing.add_argument(
            "--deep", action="store_true", help="also every file type (slower)"
        )
        listing.add_argument(
            "--signatures", action="store_true", help="check digital signatures"
        )
        listing.add_argument("--json", action="store_true", help="JSON output")
        show = sub.add_parser("show", help="everything about one entry")
        show.add_argument("id")
        show.add_argument("--json", action="store_true", help="JSON output")
        for action, verb in (("disable", "hide or block"), ("enable", "restore")):
            toggle = sub.add_parser(action, help=f"{verb} entries (ids or patterns)")
            toggle.add_argument(
                "patterns", nargs="+", help="ids or globs (shell.verb.*)"
            )
            toggle.add_argument(
                "--machine", action="store_true", help="only for this machine"
            )
            toggle.add_argument(
                "--apply", action="store_true", help="run doctor on them now"
            )
            toggle.add_argument(
                "--deep", action="store_true", help="match every file type too"
            )
        sub.add_parser(
            "restart-explorer", help="restart File Explorer (closes its windows)"
        )

    @staticmethod
    def _shell(args: argparse.Namespace) -> ShellCommand:
        """Build ``shell`` settings."""
        patterns = getattr(args, "patterns", None) or (
            [args.id] if getattr(args, "id", None) else []
        )
        return ShellCommand(
            ShellAction(args.shell_command),
            tuple(map(str, patterns)),
            search=str(getattr(args, "search", "") or ""),
            kind=str(getattr(args, "kind", "") or ""),
            scope=str(getattr(args, "scope", "") or ""),
            status=str(getattr(args, "status", "") or ""),
            app=str(getattr(args, "app", "") or ""),
            deep=bool(getattr(args, "deep", False)),
            signatures=bool(getattr(args, "signatures", False)),
            machine=bool(getattr(args, "machine", False)),
            apply=bool(getattr(args, "apply", False)),
            json=bool(getattr(args, "json", False)),
        )

    @staticmethod
    def _add_preset(commands: _SubParsers) -> None:
        """Add the preset subcommand and its actions."""
        preset = commands.add_parser(
            "preset", help="curated sets of values (e.g. copilot-plus-ai-off)"
        )
        sub = preset.add_subparsers(dest="preset_command", metavar="ACTION")
        sub.required = True
        listing = sub.add_parser("list", help="list the presets")
        listing.add_argument("--json", action="store_true", help="JSON output")
        show = sub.add_parser("show", help="every value in a preset, with its risks")
        show.add_argument("name")
        show.add_argument("--json", action="store_true", help="JSON output")
        add = sub.add_parser("add", help="add a preset's values to the config")
        add.add_argument("name")
        add.add_argument("--machine", action="store_true", help="only for this machine")
        add.add_argument(
            "--apply", action="store_true", help="run doctor on them immediately"
        )

    @staticmethod
    def _add_schedule(commands: _SubParsers) -> None:
        """Add the schedule subcommand and its actions."""
        schedule = commands.add_parser(
            "schedule", help="re-apply automatically with Task Scheduler"
        )
        sub = schedule.add_subparsers(dest="schedule_command", metavar="ACTION")
        sub.required = True
        install = sub.add_parser("install", help="create the scheduled task")
        install.add_argument(
            "--trigger",
            choices=[t.value for t in Trigger],
            default=Trigger.LOGON.value,
            help="when to run (default: %(default)s)",
        )
        install.add_argument("--at", default="09:00", help="time for daily runs")
        sub.add_parser("remove", help="delete the scheduled task")
        sub.add_parser("status", help="show the scheduled task")
