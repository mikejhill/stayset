"""The main window: navigation, scope, Check and Repair, and the pages."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, override

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QListWidget,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from stayset.gui.core import AppContext, WindowDialogs
from stayset.gui.pages import (
    CleanupPage,
    HistoryPage,
    Page,
    PresetsPage,
    SafetyPage,
    SettingsPage,
    SetupPage,
    ShellPage,
)
from stayset.gui.theme import DARK, LIGHT, StyleSheet
from stayset.gui.widgets import Build
from stayset.values import JsonShape

SCOPES: Final = (("shared", "All my machines"), ("machine", "This machine only"))


class MainWindow(QMainWindow):
    """Stayset's window. Every control has an objectName the parity test walks."""

    def __init__(self, app: AppContext, relaunch: Callable[[], bool]) -> None:
        super().__init__()
        self.setObjectName("main")
        self.setWindowTitle("Stayset")
        self.resize(1180, 760)
        self.app = app
        self._relaunch = relaunch
        self.scope = Build.combo("scope", SCOPES, "Where new values go")
        app.machine = lambda: self.scope.currentData() == "machine"
        self.pages: list[Page] = [
            SettingsPage(app),
            PresetsPage(app),
            ShellPage(app),
            CleanupPage(app),
            SafetyPage(app),
            HistoryPage(app),
            SetupPage(app),
        ]
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setAccessibleName("Sections")
        self.nav.setFixedWidth(200)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.stack = QStackedWidget()
        for page in self.pages:
            self.nav.addItem(page.title)
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.setCentralWidget(self._body())
        self.statusBar().setObjectName("status")
        if isinstance(app.dialogs, WindowDialogs):
            app.dialogs.parent = self
            app.dialogs.elevate = self.finish_elevated
            app.dialogs.status = lambda m: self.statusBar().showMessage(m, 8000)
        self._wire()
        self.nav.setCurrentRow(0)

    def _body(self) -> QWidget:
        """Header bar above the navigation and the pages."""
        self.check = Build.button(
            "check", "Check", tip="Report drift without changing anything"
        )
        self.repair = Build.button(
            "repair",
            "Repair",
            primary=True,
            admin=True,
            tip="Make the machine match your config",
        )
        self.admin_chip = Build.label(
            "Administrator" if self.app.admin else "Standard user", "chip", "admin-chip"
        )
        header = Build.row(Build.label("Stayset", "title"), stretch=True)
        for widget in (self.admin_chip, self.scope, self.check, self.repair):
            header.addWidget(widget)
        body = QWidget()
        outer = QVBoxLayout(body)
        outer.setContentsMargins(0, 0, 0, 0)
        bar = QWidget()
        bar.setLayout(header)
        header.setContentsMargins(16, 10, 16, 10)
        outer.addWidget(bar)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.nav)
        row.addWidget(self.stack, 1)
        outer.addLayout(row, 1)
        return body

    def _wire(self) -> None:
        """Header buttons, setup buttons, and keyboard shortcuts."""
        settings = self.settings_page
        self.check.clicked.connect(lambda: settings.doctor(fix=False, only=[]))
        self.repair.clicked.connect(lambda: settings.doctor(fix=True, only=[]))
        setup = self.setup_page
        setup.elevate.clicked.connect(self.restart_elevated)
        setup.quit.clicked.connect(self.close)
        for number in range(1, len(self.pages) + 1):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{number}"), self)
            shortcut.activated.connect(lambda n=number: self.nav.setCurrentRow(n - 1))
        find = QShortcut(QKeySequence("/"), self)
        find.activated.connect(self.focus_search)
        QShortcut(
            QKeySequence(QKeySequence.StandardKey.Refresh), self
        ).activated.connect(self.app.refresh)

    @property
    def settings_page(self) -> SettingsPage:
        """The settings page."""
        page = self.pages[0]
        assert isinstance(page, SettingsPage)  # noqa: S101 - fixed order
        return page

    @property
    def setup_page(self) -> SetupPage:
        """The setup page."""
        page = self.pages[-1]
        assert isinstance(page, SetupPage)  # noqa: S101 - fixed order
        return page

    def focus_search(self) -> None:
        """Jump to the settings search box."""
        self.nav.setCurrentRow(0)
        self.settings_page.search.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def finish_elevated(self, ids: list[str]) -> None:
        """Repair settings that need administrator rights through the helper."""
        self.app.elevated(
            "doctor",
            lambda r: self.app.dialogs.report(
                "Repair results", JsonShape.as_object(r) or {}
            ),
            fix=True,
            only=ids,
        )

    def restart_elevated(self) -> None:
        """Start an elevated copy of the app and close this one."""
        if self._relaunch():
            self.close()
        else:
            self.app.dialogs.error("Windows did not start Stayset as administrator.")

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        """Stop the helper with the window."""
        self.app.helper.close()
        super().closeEvent(event)


class Theme:
    """Applies the brand style sheet and follows Windows light and dark mode."""

    @staticmethod
    def apply(application: QApplication) -> None:
        """Style now and whenever the colour scheme changes."""
        hints = QGuiApplication.styleHints()

        def restyle() -> None:
            dark = hints.colorScheme() == Qt.ColorScheme.Dark
            application.setStyleSheet(StyleSheet.build(DARK if dark else LIGHT))

        hints.colorSchemeChanged.connect(lambda _s: restyle())
        restyle()
