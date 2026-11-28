"""Composition root for the native app: QApplication, helper, and window."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from importlib import resources
from typing import Final, Protocol

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from stayset.elevation import Helper, LocalHelper, PipeHelper
from stayset.gui.core import AppContext, WindowDialogs
from stayset.gui.tasks import Tasks
from stayset.gui.window import MainWindow, Theme
from stayset.service import SettingsService

APP_ID: Final = "Stayset.App"


class Elevate(Protocol):
    """Starts ``python -m stayset <arguments>`` with administrator rights."""

    def __call__(self, arguments: list[str], *, visible: bool) -> bool:
        """Return whether Windows accepted the request."""
        ...


class GuiApp:
    """Builds and runs the window.

    Args:
        service: The service the CLI also uses.
        elevate: Starts ``python -m stayset <args>`` elevated, visible or hidden.
        global_args: ``--config``/``--backend`` to pass on to the helper.
    """

    def __init__(
        self,
        service: SettingsService,
        elevate: Elevate,
        global_args: Sequence[str] = (),
    ) -> None:
        self._service = service
        self._elevate = elevate
        self._global = list(global_args)

    def helper(self) -> Helper:
        """In-process when already elevated (or no real admin exists); else a pipe."""
        environment = self._service.context.environment
        if environment.is_admin or self._service.context.backend_name != "native":
            return LocalHelper(self._service)
        return PipeHelper(
            lambda args: self._elevate([*self._global, *args], visible=False)
        )

    def run(self) -> int:
        """Show the window and run the event loop; return its exit code."""
        if sys.platform == "win32":  # pragma: no cover - taskbar grouping
            import ctypes  # noqa: PLC0415 - Windows only

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        application = QApplication.instance() or QApplication(sys.argv[:1])
        assert isinstance(application, QApplication)  # noqa: S101 - just created
        application.setApplicationName("Stayset")
        icon = resources.files("stayset.gui").joinpath("assets", "stayset.ico")
        application.setWindowIcon(QIcon(str(icon)))
        Theme.apply(application)
        context = AppContext(self._service, self.helper(), Tasks(), WindowDialogs())
        window = MainWindow(
            context, lambda: self._elevate([*self._global, "ui"], visible=True)
        )
        window.show()
        context.refresh()
        return application.exec()
