"""Tests for opening files, the Start-menu shortcut, and the ui command."""

from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path

import pytest

from stayset.backends.desktop import (
    PlainDesktop,
    RecordingDesktop,
    StartMenuShortcut,
)
from stayset.backends.system import CommandResult
from stayset.commands import CommandDispatcher, Launchers
from stayset.contract import Context
from stayset.exceptions import BackendError, UnsupportedError
from stayset.invocation import (
    ConfigAction,
    ConfigCommand,
    DoctorCommand,
    UiCommand,
)
from stayset.models import Capability
from stayset.render import Palette, Renderer
from stayset.service import SettingsService
from support.fakes import FakeRunner

pytestmark = pytest.mark.unit


class Run:
    """Dispatches commands into a buffer."""

    @staticmethod
    def cli(service: SettingsService, command: UiCommand | ConfigCommand) -> str:
        """Run a command; return its output."""
        out = io.StringIO()
        renderer = Renderer(out, Palette(color=False, unicode=True))
        assert CommandDispatcher(service, renderer).dispatch(command) == 0
        return out.getvalue()


class TestStartMenuShortcut:
    """Tests for the Start-menu shortcut."""

    def shortcut(self, runner: FakeRunner, tmp_path: Path) -> StartMenuShortcut:
        """A shortcut under a temporary APPDATA."""
        return StartMenuShortcut(runner, {"APPDATA": str(tmp_path)})

    def test_install_and_remove(self, runner: FakeRunner, tmp_path: Path) -> None:
        """Install writes the .lnk through PowerShell; remove deletes it."""
        shortcut = self.shortcut(runner, tmp_path)
        assert not shortcut.installed()
        path = shortcut.install(tmp_path / "icon's.ico")
        assert path.name == "Stayset.lnk"
        assert shortcut.installed()
        script = runner.calls[-1][-1]
        assert "-m stayset ui" in script
        assert "icon''s.ico" in script, "single quotes are doubled for PowerShell"
        assert shortcut.remove()
        assert not shortcut.remove()

    def test_install_failure_and_missing_appdata(
        self, runner: FakeRunner, tmp_path: Path
    ) -> None:
        """A PowerShell failure raises; without APPDATA nothing is installed."""
        runner.fail_next = CommandResult(1, "", "denied")
        with pytest.raises(BackendError, match="denied"):
            self.shortcut(runner, tmp_path).install(tmp_path / "i.ico")
        bare = StartMenuShortcut(runner, {})
        assert not bare.installed()
        with pytest.raises(UnsupportedError):
            _ = bare.path

    def test_command_prefers_windowless_python(self, tmp_path: Path) -> None:
        """pythonw.exe is used when it sits next to python.exe."""
        python = tmp_path / "python.exe"
        assert StartMenuShortcut.command(str(python)) == (str(python), "-m stayset ui")
        (tmp_path / "pythonw.exe").write_text("", encoding="utf-8")
        assert StartMenuShortcut.command(str(python))[0].endswith("pythonw.exe")


class TestDesktops:
    """Plain and recording desktops."""

    def test_plain_desktop_cannot_open_files(self, tmp_path: Path) -> None:
        """Outside Windows the person opens files themselves."""
        with pytest.raises(UnsupportedError, match="editor"):
            PlainDesktop().open_path(tmp_path)

    def test_recording_desktop_records(self, tmp_path: Path) -> None:
        """Every request is recorded."""
        desktop = RecordingDesktop()
        desktop.open_path(tmp_path)
        assert desktop.opened == [("path", str(tmp_path))]


class TestAppCommands:
    """CLI and service paths for the app."""

    def test_shortcut_through_cli(self, service: SettingsService) -> None:
        """--install-shortcut and --remove-shortcut work and exit."""
        assert "Added Stayset" in Run.cli(service, UiCommand(install_shortcut=True))
        assert "Removed" in Run.cli(service, UiCommand(remove_shortcut=True))
        assert "No shortcut" in Run.cli(service, UiCommand(remove_shortcut=True))
        assert service.shortcut_status()["installed"] is False

    def test_sandbox_refuses_shortcuts(
        self, service: SettingsService, ctx: Context
    ) -> None:
        """Without the shortcuts capability nothing is written to the profile."""
        bare = SettingsService(
            service.paths,
            service.store.path,
            replace(ctx, capabilities=frozenset({Capability.REGISTRY})),
        )
        with pytest.raises(UnsupportedError, match="sandbox"):
            bare.shortcut_install()
        with pytest.raises(UnsupportedError):
            bare.shortcut_remove()

    def test_config_edit_opens_the_file(self, service: SettingsService) -> None:
        """Config edit creates the config if needed and opens it."""
        text = Run.cli(service, ConfigCommand(ConfigAction.EDIT))
        assert str(service.store.path) in text
        desktop = service.context.desktop
        assert isinstance(desktop, RecordingDesktop)
        assert desktop.opened == [("path", str(service.store.path))]

    def test_ui_opens_the_native_window(self, service: SettingsService) -> None:
        """Plain ``ui`` opens the app with the global options for the helper."""
        seen: list[tuple[str, ...]] = []

        def open_app(command: UiCommand) -> int:
            seen.append(command.global_args)
            return 0

        out = io.StringIO()
        renderer = Renderer(out, Palette(color=False, unicode=True))
        dispatcher = CommandDispatcher(
            service, renderer, launchers=Launchers(open_app=open_app)
        )
        assert dispatcher.dispatch(UiCommand(global_args=("--backend", "x"))) == 0
        assert seen == [("--backend", "x")]

    def test_without_launchers_the_window_is_unavailable(
        self, service: SettingsService
    ) -> None:
        """Embedding the dispatcher never opens windows or UAC by accident."""
        out = io.StringIO()
        renderer = Renderer(out, Palette(color=False, unicode=True))
        dispatcher = CommandDispatcher(service, renderer)
        with pytest.raises(UnsupportedError, match="app window"):
            dispatcher.dispatch(UiCommand())
        with pytest.raises(UnsupportedError, match="elevate"):
            dispatcher.dispatch(DoctorCommand(elevate=True))
