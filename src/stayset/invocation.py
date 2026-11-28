"""Typed settings for one command-line invocation, one dataclass per subcommand."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from stayset.models import Category
from stayset.scheduler import Trigger


class ConfigAction(StrEnum):
    """Actions of the ``config`` subcommand."""

    PATH = "path"
    VALIDATE = "validate"
    SCHEMA = "schema"
    SHOW = "show"
    EDIT = "edit"


class ScheduleAction(StrEnum):
    """Actions of the ``schedule`` subcommand."""

    INSTALL = "install"
    REMOVE = "remove"
    STATUS = "status"


class PresetAction(StrEnum):
    """Actions of the ``preset`` subcommand."""

    LIST = "list"
    SHOW = "show"
    ADD = "add"


class ShellAction(StrEnum):
    """Actions of the ``shell`` subcommand."""

    LIST = "list"
    SHOW = "show"
    DISABLE = "disable"
    ENABLE = "enable"
    RESTART_EXPLORER = "restart-explorer"


class CleanupAction(StrEnum):
    """Actions of the ``cleanup`` subcommand."""

    JOBS = "jobs"
    PREVIEW = "preview"
    RUN = "run"
    RUNS = "runs"
    RESTORE = "restore"
    PURGE = "purge"
    APPS = "apps"
    UNINSTALL = "uninstall"


class CommandHandler(Protocol):
    """Runs each subcommand; every method returns a process exit code."""

    def handle_status(self, command: StatusCommand) -> int:
        """Run ``status``."""
        ...

    def handle_list(self, command: ListCommand) -> int:
        """Run ``list``."""
        ...

    def handle_show(self, command: ShowCommand) -> int:
        """Run ``show``."""
        ...

    def handle_get(self, command: GetCommand) -> int:
        """Run ``get``."""
        ...

    def handle_set(self, command: SetCommand) -> int:
        """Run ``set``."""
        ...

    def handle_unset(self, command: UnsetCommand) -> int:
        """Run ``unset``."""
        ...

    def handle_capture(self, command: CaptureCommand) -> int:
        """Run ``capture``."""
        ...

    def handle_cleanup(self, command: CleanupCommand) -> int:
        """Run ``cleanup``."""
        ...

    def handle_backup(self, command: BackupCommand) -> int:
        """Run ``backup``."""
        ...

    def handle_verify(self, command: VerifyCommand) -> int:
        """Run ``verify``."""
        ...

    def handle_shell(self, command: ShellCommand) -> int:
        """Run ``shell``."""
        ...

    def handle_preset(self, command: PresetCommand) -> int:
        """Run ``preset``."""
        ...

    def handle_doctor(self, command: DoctorCommand) -> int:
        """Run ``doctor``."""
        ...

    def handle_history(self, command: HistoryCommand) -> int:
        """Run ``history``."""
        ...

    def handle_undo(self, command: UndoCommand) -> int:
        """Run ``undo``."""
        ...

    def handle_init(self, command: InitCommand) -> int:
        """Run ``init``."""
        ...

    def handle_config(self, command: ConfigCommand) -> int:
        """Run ``config``."""
        ...

    def handle_schedule(self, command: ScheduleCommand) -> int:
        """Run ``schedule``."""
        ...

    def handle_ui(self, command: UiCommand) -> int:
        """Run ``ui``."""
        ...

    def handle_helper(self, command: HelperCommand) -> int:
        """Run ``helper``."""
        ...


@dataclass(frozen=True, slots=True)
class StatusCommand:
    """``status``: summary of this machine."""

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_status(self)


@dataclass(frozen=True, slots=True)
class ListCommand:
    """``list``: browse settings."""

    search: str | None = None
    category: Category | None = None
    managed: bool = False
    json: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_list(self)


@dataclass(frozen=True, slots=True)
class ShowCommand:
    """``show``: everything about one setting."""

    setting_id: str
    json: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_show(self)


@dataclass(frozen=True, slots=True)
class GetCommand:
    """``get``: print a setting's current value."""

    setting_id: str

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_get(self)


@dataclass(frozen=True, slots=True)
class SetCommand:
    """``set``: record a desired value."""

    setting_id: str
    value: str
    machine: bool = False
    apply: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_set(self)


@dataclass(frozen=True, slots=True)
class UnsetCommand:
    """``unset``: stop managing settings."""

    setting_ids: tuple[str, ...]
    machine: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_unset(self)


@dataclass(frozen=True, slots=True)
class CaptureCommand:
    """``capture``: copy current values into the config."""

    only: tuple[str, ...] = ()
    include_defaults: bool = False
    machine: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_capture(self)


@dataclass(frozen=True, slots=True)
class DoctorCommand:
    """``doctor``: check and repair settings."""

    only: tuple[str, ...] = ()
    check: bool = False
    json: bool = False
    quiet: bool = False
    elevate: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_doctor(self)


@dataclass(frozen=True, slots=True)
class HistoryCommand:
    """``history``: past changes."""

    json: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_history(self)


@dataclass(frozen=True, slots=True)
class UndoCommand:
    """``undo``: revert a run."""

    run_id: str | None = None
    json: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_undo(self)


@dataclass(frozen=True, slots=True)
class InitCommand:
    """``init``: create the config file."""

    recommended: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_init(self)


@dataclass(frozen=True, slots=True)
class ConfigCommand:
    """``config``: config file tools."""

    action: ConfigAction

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_config(self)


@dataclass(frozen=True, slots=True)
class ScheduleCommand:
    """``schedule``: manage the auto-repair task."""

    action: ScheduleAction
    trigger: Trigger = Trigger.LOGON
    at: str = "09:00"

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_schedule(self)


@dataclass(frozen=True, slots=True)
class PresetCommand:
    """``preset``: browse curated value sets and add one to the config."""

    action: PresetAction
    name: str | None = None
    machine: bool = False
    apply: bool = False
    json: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_preset(self)


@dataclass(frozen=True, slots=True)
class CleanupCommand:
    """``cleanup``: preview and run one-shot clean-ups and bulk uninstalls."""

    action: CleanupAction
    targets: tuple[str, ...] = ()
    profile: str | None = None
    min_age_days: int | None = None
    delete: bool = False
    yes: bool = False
    confirm: tuple[str, ...] = ()
    unattended: bool = False
    older_than_days: int = 7
    include_protected: bool = False
    no_restore_point: bool = False
    json: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_cleanup(self)


@dataclass(frozen=True, slots=True)
class BackupCommand:
    """``backup``: save what the next doctor run would change."""

    only: tuple[str, ...] = ()
    to: str | None = None
    name: str = "stayset"
    include_all: bool = False
    json: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_backup(self)


@dataclass(frozen=True, slots=True)
class VerifyCommand:
    """``verify``: compliance plus process and service checks."""

    only: tuple[str, ...] = ()
    preset: str | None = None
    json: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_verify(self)


@dataclass(frozen=True, slots=True)
class ShellCommand:
    """``shell``: browse and toggle Explorer shell extensions."""

    action: ShellAction
    patterns: tuple[str, ...] = ()
    search: str = ""
    kind: str = ""
    scope: str = ""
    status: str = ""
    app: str = ""
    deep: bool = False
    signatures: bool = False
    machine: bool = False
    apply: bool = False
    json: bool = False

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_shell(self)


@dataclass(frozen=True, slots=True)
class UiCommand:
    """``ui``: open the app window."""

    install_shortcut: bool = False
    remove_shortcut: bool = False
    global_args: tuple[str, ...] = ()

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_ui(self)


@dataclass(frozen=True, slots=True)
class HelperCommand:
    """``helper``: the elevated helper the app starts (hidden)."""

    pipe: str
    key: str

    def run(self, handler: CommandHandler) -> int:
        """Run this command with ``handler``."""
        return handler.handle_helper(self)


type Command = (
    StatusCommand
    | ListCommand
    | ShowCommand
    | GetCommand
    | SetCommand
    | UnsetCommand
    | CaptureCommand
    | DoctorCommand
    | HistoryCommand
    | UndoCommand
    | InitCommand
    | ConfigCommand
    | ScheduleCommand
    | PresetCommand
    | ShellCommand
    | BackupCommand
    | CleanupCommand
    | VerifyCommand
    | UiCommand
    | HelperCommand
)


@dataclass(frozen=True, slots=True)
class Invocation:
    """Global options plus the selected subcommand."""

    command: Command
    command_name: str
    config: Path | None = None
    backend: str = "native"
    log_level: int = 30
    log_file: Path | None = None
    no_color: bool = False
