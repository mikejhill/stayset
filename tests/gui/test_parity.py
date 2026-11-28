"""The GUI-completeness gate (philosophy P7).

Every CLI command, subcommand, argument, and option maps to app controls
(Qt ``objectName`` values in the window or its dialogs), or to the short list
of options that only change how text output looks or how a process starts.
Adding a CLI option without its app control fails this test.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from typing import Final

import pytest
from PySide6.QtCore import QObject

from stayset.cli import CliParser
from stayset.gui.widgets import ConfirmDialog, ReportDialog
from support.gui import Gui

pytestmark = pytest.mark.gui

# CLI path -> the app controls (objectNames) that do the same thing.
PARITY: Final[dict[str, tuple[str, ...]]] = {
    "--version": ("app-version",),
    "status": ("count", "admin-chip", "config-path"),
    "list": ("settings",),
    "list <search>": ("search",),
    "list --category": ("categories",),
    "list --managed": ("show",),
    "show": ("setting-detail",),
    "show <id>": ("settings", "setting-detail"),
    "get": ("current",),
    "get <id>": ("settings", "current"),
    "set": ("value", "save"),
    "set <id>": ("settings", "save"),
    "set <value>": ("value", "use-recommended"),
    "set --machine": ("scope",),
    "set --apply": ("apply",),
    "unset": ("unmanage",),
    "unset <ids>": ("settings", "unmanage"),
    "unset --machine": ("scope",),
    "capture": ("capture",),
    "capture <only>": ("capture", "search", "categories"),
    "capture --include-defaults": ("capture-defaults",),
    "capture --machine": ("scope",),
    "doctor": ("repair",),
    "doctor <only>": ("check-shown", "repair-shown"),
    "doctor --check": ("check",),
    "doctor --elevate": ("finish-elevated", "elevate"),
    "history": ("page-history", "history-list"),
    "undo": ("undo",),
    "undo <run>": ("history-list", "undo"),
    "init": ("init-empty",),
    "init --recommended": ("init-recommended",),
    "config": ("page-setup",),
    "config path": ("config-path",),
    "config validate": ("config-validate",),
    "config schema": ("config-schema",),
    "config show": ("config-show",),
    "config edit": ("config-open",),
    "schedule": ("schedule",),
    "schedule install": ("schedule-toggle",),
    "schedule install --trigger": ("schedule-trigger",),
    "schedule install --at": ("schedule-at",),
    "schedule remove": ("schedule-toggle",),
    "schedule status": ("schedule-status",),
    "preset": ("page-presets",),
    "preset list": ("presets",),
    "preset show": ("preset-values", "preset-notes"),
    "preset show <name>": ("presets", "preset-values"),
    "preset add": ("preset-add",),
    "preset add <name>": ("presets", "preset-add"),
    "preset add --machine": ("preset-add-machine", "scope"),
    "preset add --apply": ("preset-apply",),
    "shell": ("page-shell",),
    "shell list": ("shell-table", "shell-count"),
    "shell list <search>": ("shell-search",),
    "shell list --kind": ("shell-kind",),
    "shell list --scope": ("shell-scope",),
    "shell list --status": ("shell-status",),
    "shell list --app": ("shell-app",),
    "shell list --deep": ("shell-deep",),
    "shell list --signatures": ("shell-signatures",),
    "shell show": ("shell-details",),
    "shell show <id>": ("shell-table", "shell-details"),
    "shell disable": ("shell-disable",),
    "shell disable <patterns>": ("shell-table", "shell-disable"),
    "shell disable --machine": ("scope",),
    "shell disable --apply": ("shell-apply",),
    "shell disable --deep": ("shell-deep",),
    "shell enable": ("shell-enable",),
    "shell enable <patterns>": ("shell-table", "shell-enable"),
    "shell enable --machine": ("scope",),
    "shell enable --apply": ("shell-apply",),
    "shell enable --deep": ("shell-deep",),
    "shell restart-explorer": ("shell-restart",),
    "cleanup": ("page-cleanup",),
    "cleanup jobs": ("cleanup-jobs",),
    "cleanup preview": ("cleanup-preview", "cleanup-plan"),
    "cleanup preview <targets>": ("cleanup-jobs",),
    "cleanup preview --profile": ("cleanup-profile",),
    "cleanup preview --min-age-days": ("cleanup-min-age",),
    "cleanup preview --delete": ("cleanup-delete",),
    "cleanup run": ("cleanup-run",),
    "cleanup run <targets>": ("cleanup-jobs",),
    "cleanup run --profile": ("cleanup-profile",),
    "cleanup run --min-age-days": ("cleanup-min-age",),
    "cleanup run --delete": ("cleanup-delete",),
    "cleanup run --yes": ("confirm-ok",),
    "cleanup run --confirm": ("confirm-id",),
    "cleanup runs": ("cleanup-runs",),
    "cleanup restore": ("cleanup-restore",),
    "cleanup restore <targets>": ("cleanup-runs", "cleanup-restore"),
    "cleanup purge": ("cleanup-purge",),
    "cleanup purge --older-than-days": ("cleanup-purge-days",),
    "cleanup apps": ("apps",),
    "cleanup apps <targets>": ("apps-search",),
    "cleanup apps --include-protected": ("apps-protected",),
    "cleanup uninstall": ("apps-uninstall",),
    "cleanup uninstall <targets>": ("apps", "apps-uninstall"),
    "cleanup uninstall --confirm": ("confirm-id",),
    "cleanup uninstall --no-restore-point": ("apps-no-restore-point",),
    "backup": ("backup-run",),
    "backup <only>": ("backup-only",),
    "backup --to": ("backup-to",),
    "backup --name": ("backup-name",),
    "backup --all": ("backup-all",),
    "verify": ("verify-run",),
    "verify <only>": ("verify-only",),
    "verify --preset": ("verify-preset",),
    "ui": ("main", "quit"),
    "ui --install-shortcut": ("shortcut-toggle",),
    "ui --remove-shortcut": ("shortcut-toggle",),
    "gui": ("main", "quit"),
    "gui --install-shortcut": ("shortcut-toggle",),
    "gui --remove-shortcut": ("shortcut-toggle",),
}

# Options that only shape text output or how a process is started. The app
# shows the same data as tables, and is itself the process `ui` starts.
PRESENTATION_ONLY: Final[dict[str, str]] = {
    "--config": "launch option: `stayset --config FILE ui` opens the app on that file",
    "--backend": "launch option: `stayset --backend sandbox:F ui` opens a sandbox app",
    "--log-level": "diagnostics on stderr",
    "--log-file": "diagnostics to a file",
    "--no-color": "terminal colours",
    "list --json": "JSON output; the app shows the same data as a table",
    "show --json": "JSON output",
    "doctor --json": "JSON output",
    "doctor --quiet": "terminal brevity; the app always tabulates results",
    "history --json": "JSON output",
    "undo --json": "JSON output",
    "preset list --json": "JSON output",
    "preset show --json": "JSON output",
    "shell list --json": "JSON output",
    "shell show --json": "JSON output",
    "backup --json": "JSON output",
    "verify --json": "JSON output",
    "cleanup jobs --json": "JSON output",
    "cleanup preview --json": "JSON output",
    "cleanup run --json": "JSON output",
    "cleanup runs --json": "JSON output",
    "cleanup apps --json": "JSON output",
    "cleanup uninstall --json": "JSON output",
    "cleanup run --unattended": "scheduled runs only; in the app a person confirms",
    "helper": "internal: the elevated process the app starts and talks to",
    "helper --pipe": "internal: the app's pipe name",
    "helper --key": "internal: the app's session key",
}


class Surface:
    """The CLI tree and the app's controls."""

    @staticmethod
    def cli_paths() -> Iterator[str]:
        """Every command, subcommand, argument, and option as a path."""
        yield from Surface._walk(CliParser().parser, "")

    @staticmethod
    def _walk(parser: argparse.ArgumentParser, prefix: str) -> Iterator[str]:
        """Recurse through subparsers."""
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, sub in action.choices.items():
                    path = f"{prefix} {name}".strip()
                    yield path
                    yield from Surface._walk(sub, path)
            elif action.dest in {"help", "command"}:
                continue
            elif action.option_strings:
                yield f"{prefix} {action.option_strings[-1]}".strip()
            else:
                yield f"{prefix} <{action.dest}>".strip()

    @staticmethod
    def controls(gui: Gui) -> set[str]:
        """ObjectNames in the window and in every dialog it can open."""
        report = {"counts": {}, "findings": [{"id": "x", "status": "needs-admin"}]}
        roots: list[QObject] = [
            gui.window,
            ReportDialog("r", report, lambda _ids: None),
            ConfirmDialog("c", "s", "abcd1234", typed=True),
        ]
        names = {root.objectName() for root in roots}
        for root in roots:
            names |= {child.objectName() for child in root.findChildren(QObject)}
        return names - {""}


class TestGuiCompleteness:
    """Every CLI capability has an app control."""

    def test_every_cli_path_is_mapped(self) -> None:
        """No CLI command or option is missing from the parity map."""
        paths = set(Surface.cli_paths())
        unmapped = sorted(paths - PARITY.keys() - PRESENTATION_ONLY.keys())
        assert unmapped == [], f"add app controls and PARITY rows for: {unmapped}"
        stale = sorted((PARITY.keys() | PRESENTATION_ONLY.keys()) - paths)
        assert stale == [], f"remove parity rows for gone CLI paths: {stale}"

    def test_every_mapped_control_exists(self, gui: Gui) -> None:
        """Each mapped control is a named widget in the window or a dialog."""
        names = Surface.controls(gui)
        missing = {
            path: [c for c in controls if c not in names]
            for path, controls in PARITY.items()
            if any(c not in names for c in controls)
        }
        assert missing == {}, f"no app control with these objectNames: {missing}"

    def test_presentation_only_options_say_why(self) -> None:
        """Every exception carries a reason."""
        assert all(reason.strip() for reason in PRESENTATION_ONLY.values())
