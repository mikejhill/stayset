"""User flows through the app window, driven offscreen with pytest-qt."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QLineEdit,
    QListWidget,
    QTableWidget,
    QWidget,
)
from pytestqt.qtbot import QtBot

from stayset.gui.pages import (
    CleanupPage,
    HistoryPage,
    PresetsPage,
    SafetyPage,
    SettingsPage,
    SetupPage,
    ShellPage,
)
from stayset.gui.theme import DARK, LIGHT, StyleSheet
from support.gui import Gui
from support.jsonview import JsonView

pytestmark = pytest.mark.gui

AI_OFF = "copilot-plus-ai-off"


class Find:
    """Look up pages and controls by type and objectName."""

    @staticmethod
    def page[T: QWidget](gui: Gui, kind: type[T]) -> T:
        """The page of ``kind``."""
        return next(p for p in gui.window.pages if isinstance(p, kind))

    @staticmethod
    def cell(table: QTableWidget, row: int, column: int) -> str:
        """The text of one cell ("" when empty)."""
        item = table.item(row, column)
        return "" if item is None else item.text()

    @staticmethod
    def row(table: QTableWidget, column: int, text: str) -> int:
        """The first row whose ``column`` cell is ``text``."""
        for row in range(table.rowCount()):
            item = table.item(row, column)
            if item is not None and item.text() == text:
                return row
        raise AssertionError(f"{text!r} is not in {table.objectName()}")


class TestStartup:
    """The window opens on real data without errors."""

    def test_opens_with_every_section_and_no_errors(self, gui: Gui) -> None:
        """Seven sections; the settings table is filled; nothing failed."""
        assert gui.window.nav.count() == 7
        assert gui.window.settings_page.table.rowCount() > 50
        assert gui.dialogs.errors == []

    def test_admin_chip_says_who_is_running(self, gui: Gui, standard_gui: Gui) -> None:
        """The header says whether the app has administrator rights."""
        assert gui.window.admin_chip.text() == "Administrator"
        assert standard_gui.window.admin_chip.text() == "Standard user"


class TestSettings:
    """Find, set, apply, check, repair, capture, and undo."""

    def test_search_filters_the_table(self, gui: Gui, qtbot: QtBot) -> None:
        """Typing narrows the table to matching settings."""
        page = gui.window.settings_page
        qtbot.keyClicks(page.search, "taskbar alignment")
        assert page.table.rowCount() == 1
        assert Find.cell(page.table, 0, 2) == "taskbar.alignment"

    def test_set_then_repair_then_undo(self, gui: Gui, qtbot: QtBot) -> None:
        """Save a value, repair it into place, and undo the run."""
        page = gui.window.settings_page
        page.table.selectRow(Find.row(page.table, 2, "taskbar.alignment"))
        page.value.setCurrentText("left")
        qtbot.mouseClick(page.save, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1] == 'Taskbar alignment: will be "left"'
        qtbot.mouseClick(gui.window.repair, Qt.MouseButton.LeftButton)
        title, report = gui.dialogs.reports[-1]
        assert title == "Repair results"
        assert JsonView.as_json(report)["counts"]["fixed"] == 1
        history = Find.page(gui, HistoryPage)
        assert history.table.rowCount() == 1
        history.table.selectRow(0)
        qtbot.mouseClick(history.undo, Qt.MouseButton.LeftButton)
        assert gui.dialogs.reports[-1][0] == "Undo results"
        assert gui.helper.calls == []

    def test_check_reports_drift_without_changing(self, gui: Gui, qtbot: QtBot) -> None:
        """Check reports drift and writes nothing."""
        gui.window.app.service.set_desired("taskbar.alignment", "left")
        qtbot.mouseClick(gui.window.check, Qt.MouseButton.LeftButton)
        assert JsonView.as_json(gui.dialogs.reports[-1][1])["counts"]["drifted"] == 1
        assert gui.window.app.service.history() == []

    def test_bad_value_shows_why(self, gui: Gui, qtbot: QtBot) -> None:
        """An invalid value is refused with the reason."""
        page = gui.window.settings_page
        page.table.selectRow(Find.row(page.table, 2, "taskbar.alignment"))
        page.value.setCurrentText("sideways")
        qtbot.mouseClick(page.save, Qt.MouseButton.LeftButton)
        assert gui.dialogs.errors
        assert "sideways" in gui.dialogs.errors[-1]

    def test_machine_scope_writes_this_machine(self, gui: Gui, qtbot: QtBot) -> None:
        """With 'This machine only' the value lands in the machine section."""
        gui.window.scope.setCurrentIndex(1)
        page = gui.window.settings_page
        page.table.selectRow(Find.row(page.table, 2, "taskbar.alignment"))
        page.value.setCurrentText("left")
        qtbot.mouseClick(page.save, Qt.MouseButton.LeftButton)
        sources = gui.window.app.service.resolve().sources
        assert "machine" in str(sources["taskbar.alignment"]).lower()

    def test_capture_copies_current_values(self, gui: Gui, qtbot: QtBot) -> None:
        """Capture with a search copies only the shown settings."""
        page = gui.window.settings_page
        page.capture_defaults.setChecked(True)
        qtbot.keyClicks(page.search, "taskbar.alignment")
        qtbot.mouseClick(page.capture, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1] == "Captured 1 value(s)"


class TestElevation:
    """Admin work as a standard user goes through the helper."""

    def test_admin_repair_needs_the_helper(
        self, standard_gui: Gui, qtbot: QtBot
    ) -> None:
        """A preset's add-and-repair runs in the helper, not in the window."""
        page = Find.page(standard_gui, PresetsPage)
        page.list.setCurrentRow(
            next(i for i, p in enumerate(page.presets) if p["name"] == AI_OFF)
        )
        qtbot.mouseClick(page.apply, Qt.MouseButton.LeftButton)
        assert standard_gui.helper.calls[0] == (
            "add_preset",
            {"name": AI_OFF, "machine": False},
        )
        assert standard_gui.dialogs.reports[-1][0] == "Repair results"

    def test_undo_goes_through_the_helper(
        self, standard_gui: Gui, qtbot: QtBot
    ) -> None:
        """Undo may touch machine-wide keys, so it runs elevated."""
        service = standard_gui.window.app.service
        service.set_desired("taskbar.alignment", "left")
        service.doctor(fix=True)
        standard_gui.window.app.refresh()
        history = Find.page(standard_gui, HistoryPage)
        history.table.selectRow(0)
        qtbot.mouseClick(history.undo, Qt.MouseButton.LeftButton)
        assert standard_gui.helper.calls[0][0] == "undo"

    def test_restart_as_administrator(self, gui: Gui, qtbot: QtBot) -> None:
        """Restart asks Windows for an elevated copy."""
        qtbot.mouseClick(gui.window.setup_page.elevate, Qt.MouseButton.LeftButton)
        assert gui.relaunches == [True]

    def test_finish_as_administrator(self, standard_gui: Gui) -> None:
        """'Finish as administrator' repairs only the needs-admin settings."""
        standard_gui.window.finish_elevated(["edge.sidebar"])
        assert standard_gui.helper.calls == [
            ("doctor", {"fix": True, "only": ["edge.sidebar"]})
        ]

    def test_closing_stops_the_helper(self, gui: Gui) -> None:
        """The helper exits with the window."""
        gui.window.close()
        assert gui.helper.closed


class TestPresets:
    """Review and add presets."""

    def test_shows_values_and_notes(self, gui: Gui) -> None:
        """Selecting a preset lists its values with safety marks."""
        page = Find.page(gui, PresetsPage)
        page.list.setCurrentRow(
            next(i for i, p in enumerate(page.presets) if p["name"] == AI_OFF)
        )
        assert page.values.rowCount() == 13
        marks = {Find.cell(page.values, r, 2) for r in range(13)}
        assert any("admin" in m for m in marks)

    def test_add_writes_the_config(self, gui: Gui, qtbot: QtBot) -> None:
        """Add writes the preset's values without applying them."""
        page = Find.page(gui, PresetsPage)
        page.list.setCurrentRow(
            next(i for i, p in enumerate(page.presets) if p["name"] == AI_OFF)
        )
        qtbot.mouseClick(page.add, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1].startswith("Added 13 value(s)")
        assert gui.window.app.service.history() == []


class TestShell:
    """The context-menu manager."""

    def test_lists_entries_with_counts(self, gui: Gui) -> None:
        """The table and the count agree."""
        page = Find.page(gui, ShellPage)
        assert page.count.text().startswith(f"{page.table.rowCount()} entries")

    def test_toggle_needs_a_selection(self, gui: Gui, qtbot: QtBot) -> None:
        """Disable without a selection explains what to do."""
        page = Find.page(gui, ShellPage)
        page.table.clearSelection()
        qtbot.mouseClick(page.disable, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1].startswith("Select one or more")


class TestCleanup:
    """Preview before run; confirm by plan id."""

    def test_preview_needs_a_choice(self, gui: Gui, qtbot: QtBot) -> None:
        """Preview with nothing chosen says so."""
        page = Find.page(gui, CleanupPage)
        qtbot.mouseClick(page.preview, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1] == "Choose jobs or a profile first"

    def test_lists_jobs_and_apps(self, gui: Gui) -> None:
        """Every job is a check box; protected apps are hidden by default."""
        page = Find.page(gui, CleanupPage)
        assert page.jobs.count() >= 5
        assert all(not a["protected"] for a in page.shown_apps)

    def test_declined_confirmation_runs_nothing(self, gui: Gui, qtbot: QtBot) -> None:
        """Cancelling the confirmation leaves everything in place."""
        page = Find.page(gui, CleanupPage)
        first = page.jobs.item(0)
        assert first is not None
        first.setCheckState(Qt.CheckState.Checked)
        gui.dialogs.answer = False
        qtbot.mouseClick(page.run_jobs, Qt.MouseButton.LeftButton)
        assert gui.window.app.service.cleanup_runs() == []


class TestSafetyAndSetup:
    """Backup, verify, config, and schedule."""

    def test_verify_preset(self, gui: Gui, qtbot: QtBot) -> None:
        """Verify reports problems before the preset is repaired."""
        page = Find.page(gui, SafetyPage)
        gui.window.app.service.add_preset(AI_OFF)
        page.preset.setCurrentIndex(page.preset.findData(AI_OFF))
        qtbot.mouseClick(page.run_verify, Qt.MouseButton.LeftButton)
        assert page.verify_result.text().startswith("Problems remain.")

    def test_backup(self, gui: Gui, qtbot: QtBot, tmp_path: Path) -> None:
        """Backup reports what it saved and where."""
        page = Find.page(gui, SafetyPage)
        gui.window.app.service.set_desired("taskbar.alignment", "left")
        page.to.setText(str(tmp_path / "backup"))
        qtbot.mouseClick(page.run_backup, Qt.MouseButton.LeftButton)
        assert page.backup_result.text().startswith("Backed up 1 setting(s)")

    def test_config_tools(self, gui: Gui, qtbot: QtBot) -> None:
        """Create, validate, and show the effective config."""
        page = Find.page(gui, SetupPage)
        qtbot.mouseClick(page.init_empty, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(page.validate, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(page.show_config, Qt.MouseButton.LeftButton)
        names = [name for name, _ in gui.dialogs.texts]
        assert names == ["config-check", "config-show-view"]
        assert gui.dialogs.texts[0][1] == "The config is valid."

    def test_schedule_toggle(self, gui: Gui, qtbot: QtBot) -> None:
        """Turn on installs the task; the button then offers Turn off."""
        page = Find.page(gui, SetupPage)
        qtbot.mouseClick(page.toggle_schedule, Qt.MouseButton.LeftButton)
        assert page.toggle_schedule.text() == "Turn off"


class TestAccessibilityAndKeyboard:
    """Every control is named and reachable without a mouse."""

    def test_every_control_has_an_accessible_name(self, gui: Gui) -> None:
        """Buttons have text; inputs, lists, and tables have accessible names."""
        unnamed = []
        for widget in gui.window.findChildren(QWidget):
            if isinstance(widget, QAbstractButton):
                name = widget.text() or widget.accessibleName()
            elif isinstance(widget, QLineEdit | QComboBox | QListWidget | QTableWidget):
                name = widget.accessibleName() or widget.objectName()
            else:
                continue
            if (
                not name
                and widget.objectName()
                and not widget.objectName().startswith("qt_")
            ):
                unnamed.append(widget.objectName())
        assert unnamed == []

    def test_ctrl_number_switches_sections(self, gui: Gui) -> None:
        """Ctrl+1..7 jump to each section."""
        shortcuts = {s.key().toString(): s for s in gui.window.findChildren(QShortcut)}
        assert {f"Ctrl+{n}" for n in range(1, 8)} <= shortcuts.keys()
        assert {"/", "F5"} <= shortcuts.keys()
        shortcuts["Ctrl+3"].activated.emit()
        assert gui.window.stack.currentWidget() is Find.page(gui, ShellPage)

    def test_slash_focuses_search(self, gui: Gui) -> None:
        """'/' jumps to the settings search box from anywhere."""
        gui.window.nav.setCurrentRow(5)
        gui.window.focus_search()
        assert gui.window.stack.currentWidget() is gui.window.settings_page
        assert gui.window.focusWidget() is gui.window.settings_page.search

    def test_confirm_defaults_to_cancel(self, gui: Gui) -> None:
        """Enter in a typed confirmation never runs the plan."""
        from stayset.gui.widgets import ConfirmDialog  # noqa: PLC0415

        dialog = ConfirmDialog("Run", "s", "abcd1234", typed=True)
        ok = dialog.findChild(QAbstractButton, "confirm-ok")
        assert ok is not None
        assert not ok.isEnabled()
        assert dialog.field is not None
        dialog.field.setText("abcd1234")
        assert ok.isEnabled()
        del gui


class TestTheme:
    """Light and dark style sheets from the brand palette."""

    def test_both_themes_use_the_accent(self) -> None:
        """Each sheet carries its own accent colour."""
        assert LIGHT.accent in StyleSheet.build(LIGHT)
        assert DARK.accent in StyleSheet.build(DARK)
        assert StyleSheet.colour(DARK, "drifted") == DARK.warn
        assert StyleSheet.colour(LIGHT, "unknown-state") == LIGHT.muted

    def test_settings_page_type(self, gui: Gui) -> None:
        """The settings page is first, setup last (header buttons rely on it)."""
        assert isinstance(gui.window.pages[0], SettingsPage)
        assert isinstance(gui.window.pages[-1], SetupPage)
