"""Builders for the Qt app in tests: an offscreen window over a service."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import dataclass, field

from pytestqt.qtbot import QtBot

from stayset.elevation import LocalHelper
from stayset.gui.core import AppContext, RecordingDialogs
from stayset.gui.tasks import Tasks
from stayset.gui.window import MainWindow
from stayset.service import SettingsService


@dataclass
class FakeHelper:
    """Records elevated calls and runs them in-process."""

    service: SettingsService
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    closed: bool = False

    def call(self, op: str, **args: object) -> object:
        """Record, then run through the real allow-list."""
        self.calls.append((op, args))
        return LocalHelper(self.service).call(op, **args)

    def close(self) -> None:
        """Record the close."""
        self.closed = True


@dataclass
class Gui:
    """A window with its recording dialogs and helper."""

    window: MainWindow
    dialogs: RecordingDialogs
    helper: FakeHelper
    relaunches: list[bool]


class GuiFactory:
    """Builds windows for tests."""

    @staticmethod
    def build(qtbot: QtBot, service: SettingsService) -> Gui:
        """A window over ``service``; background work runs inline."""
        dialogs = RecordingDialogs()
        helper = FakeHelper(service)
        relaunches: list[bool] = []

        def relaunch() -> bool:
            relaunches.append(True)
            return True

        context = AppContext(service, helper, Tasks(synchronous=True), dialogs)
        window = MainWindow(context, relaunch)
        qtbot.addWidget(window)
        context.refresh()
        return Gui(window, dialogs, helper, relaunches)
