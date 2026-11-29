"""User-experience checks for the CLI, and CLI/UI feature parity."""

from __future__ import annotations

import argparse
import inspect
import io
import json
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

from stayset import commands as commands_module
from stayset import elevation as elevation_module
from stayset.cli import CliParser
from stayset.commands import CommandDispatcher
from stayset.gui import pages as pages_module
from stayset.gui import window as window_module
from stayset.render import Palette, Renderer
from stayset.service import SettingsService

pytestmark = pytest.mark.ux

# Everything a person can do. Each must be reachable from the CLI and the UI.
USER_OPERATIONS = [
    "views",
    "view",
    "set_desired",
    "unset",
    "doctor",
    "apply_now",
    "capture",
    "init",
    "history",
    "undo",
    "validate_config",
    "schema",
    "schedule",
    "unschedule",
    "schedule_status",
    "summary",
    "presets",
    "preset",
    "add_preset",
    "shell_entries",
    "shell_entry",
    "shell_set",
    "restart_explorer",
]


# The app loads every setting or preset once and shows one from that list.
APP_EQUIVALENT = {"view": "views", "preset": "presets"}


class Cli:
    """Runs the CLI as a user would."""

    @staticmethod
    def run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
        """Run the CLI in a subprocess and capture its output."""
        return subprocess.run(  # noqa: S603 - fixed argv
            [sys.executable, "-m", "stayset", *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            check=False,
            encoding="utf-8",
            errors="replace",
        )


class TestParity:
    """Tests for Parity."""

    @pytest.mark.parametrize("operation", USER_OPERATIONS)
    def test_operation_reachable_from_cli(self, operation: str) -> None:
        """Operation reachable from CLI."""
        assert f"self._service.{operation}(" in inspect.getsource(commands_module)

    @pytest.mark.parametrize("operation", USER_OPERATIONS)
    def test_operation_reachable_from_app(self, operation: str) -> None:
        """Operation reachable from the app window (directly or via the helper)."""
        source = "".join(
            inspect.getsource(m)
            for m in (pages_module, window_module, elevation_module)
        )
        name = APP_EQUIVALENT.get(operation, operation)
        assert re.search(rf"service\.{name}\b", source), name

    def test_every_parser_command_has_a_handler(self, service: SettingsService) -> None:
        """Every parser command has a handler."""
        parser = CliParser().parser
        subparsers = next(a for a in parser._actions if a.dest == "command")
        assert isinstance(subparsers, argparse._SubParsersAction)
        names = sorted(subparsers.choices)
        dispatcher = CommandDispatcher(
            service, Renderer(io.StringIO(), Palette(color=False, unicode=True))
        )
        assert names == dispatcher.commands


class TestHelp:
    """Tests for Help."""

    def test_top_level_help_lists_commands_and_examples(
        self, cli_env: dict[str, str]
    ) -> None:
        """Top level help lists commands and examples."""
        result = Cli.run(cli_env, "--help")
        assert result.returncode == 0
        for command in [
            "list",
            "show",
            "set",
            "doctor",
            "undo",
            "capture",
            "ui",
            "schedule",
        ]:
            assert command in result.stdout
        assert "examples:" in result.stdout

    @pytest.mark.parametrize(
        "command",
        [
            "list",
            "show",
            "get",
            "set",
            "unset",
            "capture",
            "doctor",
            "history",
            "undo",
            "init",
            "config",
            "schedule",
            "ui",
            "status",
        ],
    )
    def test_every_command_has_help(
        self, cli_env: dict[str, str], command: str
    ) -> None:
        """Every command has help."""
        result = Cli.run(cli_env, command, "--help")
        assert result.returncode == 0
        assert "usage:" in result.stdout

    def test_version(self, cli_env: dict[str, str]) -> None:
        """--version prints the installed package version."""
        expected = metadata.version("stayset")
        assert Cli.run(cli_env, "--version").stdout.strip() == expected


class TestOutput:
    """Tests for Output."""

    def test_no_color_when_piped_or_requested(
        self, cli_env: dict[str, str], tmp_path: Path
    ) -> None:
        """No color when piped or requested."""
        result = Cli.run(
            cli_env, "--backend", f"sandbox:{tmp_path / 'r.json'}", "list", "edge"
        )
        assert "\033[" not in result.stdout

    def test_ascii_fallback_on_legacy_consoles(
        self, cli_env: dict[str, str], tmp_path: Path
    ) -> None:
        """Ascii fallback on legacy consoles."""
        env = {**cli_env, "PYTHONIOENCODING": "cp1252"}
        sandbox = f"sandbox:{tmp_path / 'r.json'}"
        Cli.run(env, "--backend", sandbox, "set", "taskbar.alignment", "left")
        result = Cli.run(env, "--backend", sandbox, "doctor", "--check")
        assert result.returncode == 3
        assert "xx drifted" in result.stdout
        assert "✗" not in result.stdout

    def test_errors_are_one_clear_line(
        self, cli_env: dict[str, str], tmp_path: Path
    ) -> None:
        """Errors are one clear line."""
        result = Cli.run(
            cli_env, "--backend", f"sandbox:{tmp_path / 'r.json'}", "show", "nope.nope"
        )
        assert result.returncode == 1
        lines = result.stderr.strip().splitlines()
        assert lines == ["ERROR: Unknown setting 'nope.nope'."]
        assert result.stdout == ""

    def test_diagnostics_go_to_stderr_data_to_stdout(
        self, cli_env: dict[str, str], tmp_path: Path
    ) -> None:
        """Diagnostics go to stderr data to stdout."""
        sandbox = f"sandbox:{tmp_path / 'r.json'}"
        result = Cli.run(
            cli_env,
            "--backend",
            sandbox,
            "--log-level",
            "INFO",
            "get",
            "taskbar.alignment",
        )
        assert result.stdout == '"center"\n'
        result = Cli.run(
            cli_env, "--backend", sandbox, "--log-level", "INFO", "doctor", "--json"
        )
        assert json.loads(result.stdout)["healthy"] is True
        assert "INFO: Doctor examined 0 settings" in result.stderr

    def test_list_shows_admin_and_current_value(
        self, cli_env: dict[str, str], tmp_path: Path
    ) -> None:
        """List shows admin and current value."""
        result = Cli.run(
            cli_env,
            "--backend",
            f"sandbox:{tmp_path / 'r.json'}",
            "list",
            "--category",
            "browsers",
        )
        assert "(admin)" in result.stdout
        assert "now: not configured" in result.stdout
        assert "EXPLORER" not in result.stdout

    def test_show_explains_where_and_when(
        self, cli_env: dict[str, str], tmp_path: Path
    ) -> None:
        """Show explains where and when."""
        result = Cli.run(
            cli_env,
            "--backend",
            f"sandbox:{tmp_path / 'r.json'}",
            "show",
            "explorer.classic_context_menu",
        )
        for label in ["location", "values", "takes effect", "recommended", "current"]:
            assert label in result.stdout
        assert "restart File Explorer" in result.stdout
