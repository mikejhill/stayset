"""Longer app flows: context menu, clean-up, uninstall, and setup."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from stayset.backends.registry import MemoryRegistry
from stayset.backends.signatures import MemorySignatures, Signature
from stayset.backends.system import Environment
from stayset.config import AppPaths
from stayset.contract import Context
from stayset.gui.pages import (
    CleanupPage,
    PresetsPage,
    SettingsPage,
    SetupPage,
    ShellPage,
)
from stayset.service import SettingsService
from support.gui import Gui, GuiFactory
from support.jsonview import JsonView
from support.shell import ShellFixture

pytestmark = pytest.mark.gui


@pytest.fixture
def shell_gui(
    qtbot: QtBot, ctx: Context, environment: Environment, paths: AppPaths
) -> Gui:
    """The app over a registry with every kind of shell registration."""
    registry = MemoryRegistry()
    ShellFixture(registry).build()
    ShellFixture.send_to(Path(environment.variables["APPDATA"]))
    env = replace(
        environment, variables={**environment.variables, "SystemRoot": "C:\\Windows"}
    )
    shell_ctx = replace(
        ctx,
        registry=registry,
        environment=env,
        packages=ShellFixture.packages(),
        signatures=MemorySignatures(
            {"C:\\Program Files\\7-Zip\\7-zip.dll": Signature("NotSigned")}
        ),
    )
    return GuiFactory.build(qtbot, SettingsService(paths, paths.config, shell_ctx))


class Page:
    """Typed page lookup."""

    @staticmethod
    def get[T](gui: Gui, kind: type[T]) -> T:
        """The page of ``kind``."""
        return next(p for p in gui.window.pages if isinstance(p, kind))


class TestShellFlows:
    """Disable, enable, inspect, and restart."""

    def test_disable_and_apply_then_enable(self, shell_gui: Gui, qtbot: QtBot) -> None:
        """A selected verb is disabled and applied, then put back."""
        page = Page.get(shell_gui, ShellPage)
        assert page.table.rowCount() > 0
        row = next(i for i, r in enumerate(page.rows) if r["toggleable"])
        page.table.selectRow(row)
        qtbot.mouseClick(page.disable, Qt.MouseButton.LeftButton)
        assert shell_gui.dialogs.reports[-1][0] == "Repair results"
        assert page.rows[row]["status"] == "disabled"
        page.table.selectRow(row)
        page.apply_now.setChecked(False)
        qtbot.mouseClick(page.enable, Qt.MouseButton.LeftButton)
        assert shell_gui.dialogs.notices[-1].endswith("repair to apply")

    def test_details_and_filters(self, shell_gui: Gui, qtbot: QtBot) -> None:
        """Details show the entry; facets rescan."""
        page = Page.get(shell_gui, ShellPage)
        page.table.selectRow(0)
        qtbot.mouseClick(page.details, Qt.MouseButton.LeftButton)
        assert shell_gui.dialogs.texts[-1][0] == "shell-detail"
        page.status.setCurrentIndex(page.status.findData("disabled"))
        assert page.table.rowCount() == 0
        qtbot.mouseClick(page.refresh, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(page.restart, Qt.MouseButton.LeftButton)
        assert shell_gui.dialogs.notices[-1].startswith("Explorer restart:")

    def test_machine_wide_entry_as_standard_user(
        self, qtbot: QtBot, shell_gui: Gui
    ) -> None:
        """Entries that need admin go through the helper when not elevated."""
        service = shell_gui.window.app.service
        standard = replace(
            service.context,
            environment=replace(service.context.environment, is_admin=False),
        )
        gui = GuiFactory.build(
            qtbot, SettingsService(service.paths, service.store.path, standard)
        )
        page = Page.get(gui, ShellPage)
        row = next(
            i
            for i, r in enumerate(page.rows)
            if r["toggleable"] and r["requires_admin"]
        )
        page.table.selectRow(row)
        qtbot.mouseClick(page.disable, Qt.MouseButton.LeftButton)
        assert gui.helper.calls[0][0] == "shell_apply"


class TestCleanupFlows:
    """Preview, confirm, run, restore, purge, and uninstall."""

    def test_preview_shows_each_plan(self, gui: Gui, qtbot: QtBot) -> None:
        """The tree lists one plan per chosen job."""
        page = Page.get(gui, CleanupPage)
        for i in range(page.jobs.count()):
            item = page.jobs.item(i)
            assert item is not None
            item.setCheckState(Qt.CheckState.Checked)
        page.min_age.setValue(3)
        qtbot.mouseClick(page.preview, Qt.MouseButton.LeftButton)
        assert page.tree.topLevelItemCount() == page.jobs.count()

    def test_typed_plan_runs_after_confirmation(self, gui: Gui, qtbot: QtBot) -> None:
        """The Recycle Bin asks for its plan id, then runs."""
        page = Page.get(gui, CleanupPage)
        self.choose(page, "recycle-bin")
        qtbot.mouseClick(page.run_jobs, Qt.MouseButton.LeftButton)
        assert gui.dialogs.confirms[0][1] is True
        assert gui.dialogs.texts[-1][0] == "cleanup-results"
        assert "recycle-bin: 1 done" in gui.dialogs.texts[-1][1]

    def test_admin_job_as_standard_user(self, standard_gui: Gui, qtbot: QtBot) -> None:
        """A job that needs admin runs through the helper with the consent."""
        page = Page.get(standard_gui, CleanupPage)
        self.choose(page, "delivery-optimization")
        qtbot.mouseClick(page.run_jobs, Qt.MouseButton.LeftButton)
        op, args = standard_gui.helper.calls[0]
        assert op == "cleanup_run"
        assert args["jobs"] == ["delivery-optimization"]
        assert args["yes"] is True

    def test_nothing_to_clean(self, gui: Gui, qtbot: QtBot) -> None:
        """An empty plan says so instead of asking."""
        page = Page.get(gui, CleanupPage)
        self.choose(page, "crash-dumps")
        qtbot.mouseClick(page.run_jobs, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1] == "Nothing to clean up"
        assert gui.dialogs.confirms == []

    def test_runs_restore_and_purge(self, gui: Gui, qtbot: QtBot) -> None:
        """Restore needs a selected run; purge reports how many it removed."""
        page = Page.get(gui, CleanupPage)
        qtbot.mouseClick(page.restore, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1] == "Select a run first"
        qtbot.mouseClick(page.purge, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1] == "Purged 0 run(s)"

    def test_uninstall_through_the_helper(
        self, standard_gui: Gui, qtbot: QtBot
    ) -> None:
        """Uninstall always confirms by typing and runs elevated."""
        page = Page.get(standard_gui, CleanupPage)
        qtbot.mouseClick(page.uninstall, Qt.MouseButton.LeftButton)
        assert standard_gui.dialogs.notices[-1] == "Select apps first"
        page.apps.selectRow(0)
        qtbot.mouseClick(page.uninstall, Qt.MouseButton.LeftButton)
        assert standard_gui.dialogs.confirms[-1][1] is True
        assert standard_gui.helper.calls[0][0] == "uninstall"

    def test_profile_choice(self, gui: Gui) -> None:
        """Profiles from the config appear in the list."""
        service = gui.window.app.service
        service.store.path.parent.mkdir(parents=True, exist_ok=True)
        service.store.path.write_text(
            '{"cleanup": {"profiles": {"weekly": {"jobs": ["temp-user"], '
            '"min_age_days": 3}}}}',
            encoding="utf-8",
        )
        gui.window.app.refresh()
        page = Page.get(gui, CleanupPage)
        page.profile.setCurrentIndex(page.profile.findData("weekly"))
        jobs, options = page.selection()
        assert (jobs, options.min_age_days) == (["temp-user"], 3)

    @staticmethod
    def choose(page: CleanupPage, job: str) -> None:
        """Check exactly one job."""
        for i in range(page.jobs.count()):
            item = page.jobs.item(i)
            assert item is not None
            checked = item.data(Qt.ItemDataRole.UserRole) == job
            item.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )


class TestSettingDetail:
    """Apply, unmanage, and recommended values from the detail panel."""

    def test_apply_unmanage_recommended(self, gui: Gui, qtbot: QtBot) -> None:
        """Each detail button acts on the selected setting."""
        page = Page.get(gui, SettingsPage)
        gui.window.app.service.set_desired("taskbar.alignment", "left")
        gui.window.app.refresh()
        row = next(
            i
            for i in range(page.table.rowCount())
            if (item := page.table.item(i, 2)) and item.text() == "taskbar.alignment"
        )
        page.table.selectRow(row)
        qtbot.mouseClick(page.apply, Qt.MouseButton.LeftButton)
        assert JsonView.as_json(gui.dialogs.reports[-1][1])["findings"][0][
            "status"
        ] == ("fixed")
        page.table.selectRow(row)
        qtbot.mouseClick(page.unmanage, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1].endswith("is no longer managed")

    def test_filters(self, gui: Gui) -> None:
        """Area and show filters narrow the table."""
        page = Page.get(gui, SettingsPage)
        everything = page.table.rowCount()
        page.category.setCurrentIndex(1)
        assert 0 < page.table.rowCount() < everything
        page.category.setCurrentIndex(0)
        page.show_filter.setCurrentIndex(page.show_filter.findData("managed"))
        assert page.table.rowCount() == 0


class TestSetupFlows:
    """Shortcut, schema, open, and presets as admin."""

    def test_shortcut_and_schema(self, gui: Gui, qtbot: QtBot) -> None:
        """The shortcut toggles; the schema opens as text."""
        page = Page.get(gui, SetupPage)
        qtbot.mouseClick(page.shortcut, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1] == "Added to the Start menu"
        assert page.shortcut.text() == "Remove from Start menu"
        qtbot.mouseClick(page.shortcut, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1] == "Removed from the Start menu"
        qtbot.mouseClick(page.schema, Qt.MouseButton.LeftButton)
        assert gui.dialogs.texts[-1][0] == "config-schema-view"
        qtbot.mouseClick(page.open, Qt.MouseButton.LeftButton)
        assert gui.dialogs.notices[-1].startswith("Opened ")

    def test_schedule_as_standard_user(self, standard_gui: Gui, qtbot: QtBot) -> None:
        """Scheduling goes through the helper; daily shows the time."""
        page = Page.get(standard_gui, SetupPage)
        page.trigger.setCurrentIndex(page.trigger.findData("daily"))
        assert not page.at.isHidden()
        qtbot.mouseClick(page.toggle_schedule, Qt.MouseButton.LeftButton)
        op, args = standard_gui.helper.calls[0]
        assert (op, args["action"], args["trigger"]) == ("schedule", "install", "daily")

    def test_preset_apply_as_admin(self, gui: Gui, qtbot: QtBot) -> None:
        """Add and repair runs in-process when already elevated."""
        page = Page.get(gui, PresetsPage)
        page.list.setCurrentRow(
            next(
                i
                for i, p in enumerate(page.presets)
                if p["name"] == "copilot-plus-ai-off"
            )
        )
        qtbot.mouseClick(page.apply, Qt.MouseButton.LeftButton)
        assert gui.helper.calls == []
        report = JsonView.as_json(gui.dialogs.reports[-1][1])
        assert report["counts"]["fixed"] == 13

    def test_quit_closes_the_window(self, gui: Gui, qtbot: QtBot) -> None:
        """Quit closes the window and stops the helper."""
        gui.window.show()
        qtbot.mouseClick(gui.window.setup_page.quit, Qt.MouseButton.LeftButton)
        assert gui.helper.closed
