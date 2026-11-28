"""The app's sections: settings, presets, context menu, clean-up, and more."""

from __future__ import annotations

import json
from typing import Final, override

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTabWidget,
    QTimeEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from stayset.cleanup.jobs import PlanOptions
from stayset.cleanup.model import Confirmation, Plan
from stayset.cleanup.service import Consent
from stayset.gui.core import AppContext
from stayset.gui.widgets import Build
from stayset.models import Category
from stayset.render import Sizes
from stayset.scheduler import Trigger
from stayset.shell.manager import ShellFilter
from stayset.shell.model import ShellKind, ShellScope
from stayset.values import JsonObject, JsonShape

ALL: Final = ""
SHOW_CHOICES: Final = (
    ("all", "All settings"),
    ("managed", "Managed"),
    ("drifted", "Needs attention"),
)


class Page(QWidget):
    """A section with a title, a lead sentence, and a reload method."""

    def __init__(self, app: AppContext, name: str, title: str, lead: str) -> None:
        super().__init__()
        self.app = app
        self.title = title
        self.setObjectName(name)
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(20, 16, 20, 16)
        self.layout_.addWidget(Build.label(title, "heading"))
        self.layout_.addWidget(Build.label(lead, "muted"))
        app.refreshers.append(self.reload)

    def reload(self) -> None:
        """Re-read what the page shows."""


class SettingsPage(Page):
    """Browse, set, apply, and capture settings."""

    def __init__(self, app: AppContext) -> None:
        super().__init__(
            app,
            "page-settings",
            "Settings",
            "Every setting Stayset knows, with its current and desired value.",
        )
        self.rows: list[JsonObject] = []
        self.search = Build.line("search", "Search settings (/)")
        categories = [
            (ALL, "Every area"),
            *((c.value, c.value.replace("-", " ")) for c in Category),
        ]
        self.category = Build.combo("categories", categories, "Area")
        self.show_filter = Build.combo("show", SHOW_CHOICES, "Show")
        self.check_shown = Build.button("check-shown", "Check shown")
        self.repair_shown = Build.button("repair-shown", "Repair shown", admin=True)
        self.capture_defaults = Build.check(
            "capture-defaults", "Include Windows defaults"
        )
        self.capture = Build.button(
            "capture",
            "Capture",
            tip="Copy current values of the shown settings into your config",
        )
        filters = Build.row(self.search, self.category, self.show_filter, stretch=False)
        actions = Build.row(
            self.check_shown, self.repair_shown, self.capture_defaults, self.capture
        )
        self.count = Build.label("", "muted", "count")
        self.table = Build.table("settings", ["State", "Setting", "Id", "Now", "Want"])
        self.detail = self._detail()
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.table)
        splitter.addWidget(self.detail)
        splitter.setSizes([700, 380])
        for layout in (filters, actions):
            self.layout_.addLayout(layout)
        self.layout_.addWidget(self.count)
        self.layout_.addWidget(splitter, 1)
        self.search.textChanged.connect(self.refill)
        self.category.currentIndexChanged.connect(self.refill)
        self.show_filter.currentIndexChanged.connect(self.refill)
        self.table.itemSelectionChanged.connect(self.select)
        self.check_shown.clicked.connect(lambda: self.doctor(fix=False))
        self.repair_shown.clicked.connect(lambda: self.doctor(fix=True))
        self.capture.clicked.connect(self.capture_values)

    def _detail(self) -> QGroupBox:
        """The panel that edits one setting."""
        box = QGroupBox("Selected setting")
        box.setObjectName("setting-detail")
        form = QFormLayout(box)
        self.d_title = Build.label("Select a setting", "heading", "detail-title")
        self.d_summary = Build.label("", "muted")
        self.d_facts = Build.label("", "muted", "detail-facts")
        self.d_current = Build.label("", name="current")
        self.value = QComboBox()
        self.value.setObjectName("value")
        self.value.setEditable(True)
        self.value.setAccessibleName("Desired value")
        self.save = Build.button("save", "Save", primary=True)
        self.apply = Build.button("apply", "Apply now", admin=True)
        self.unmanage = Build.button(
            "unmanage", "Unmanage", tip="Stop managing; the machine is left as it is"
        )
        self.recommended = Build.button("use-recommended", "Use recommended")
        form.addRow(self.d_title)
        form.addRow(self.d_summary)
        form.addRow("Now", self.d_current)
        form.addRow("Want", self.value)
        form.addRow(Build.row(self.save, self.apply, self.unmanage, self.recommended))
        form.addRow(self.d_facts)
        self.save.clicked.connect(self.save_value)
        self.apply.clicked.connect(self.apply_one)
        self.unmanage.clicked.connect(self.unmanage_one)
        self.recommended.clicked.connect(self.use_recommended)
        return box

    @override
    def reload(self) -> None:
        """Load every setting view."""
        self.app.run(
            lambda: [v.to_dict() for v in self.app.service.views()], self._loaded
        )

    def _loaded(self, rows: object) -> None:
        """Keep and show loaded rows."""
        self.rows = [
            JsonShape.as_object(r) or {} for r in JsonShape.as_list(rows) or []
        ]
        self.refill()

    def visible(self) -> list[JsonObject]:
        """Rows that pass the search, area, and show filters."""
        words = self.search.text().lower().split()
        area, show = self.category.currentData(), self.show_filter.currentData()
        kept = []
        for row in self.rows:
            hay = " ".join(
                str(row.get(k) or "") for k in ("id", "title", "summary", "app")
            ).lower()
            if area and row["category"] != area:
                continue
            if show == "managed" and not row["managed"]:
                continue
            if show == "drifted" and row["state"] not in {"drifted", "invalid"}:
                continue
            if all(w in hay for w in words):
                kept.append(row)
        return kept

    def refill(self) -> None:
        """Fill the table."""
        rows = self.visible()
        managed = sum(1 for r in self.rows if r["managed"])
        drifted = sum(1 for r in self.rows if r["state"] == "drifted")
        self.count.setText(
            f"{len(rows)} shown · {managed} managed · {drifted} need attention"
        )
        Build.fill(
            self.table,
            [
                [
                    str(r["state"]),
                    str(r["title"]),
                    str(r["id"]),
                    self._now(r),
                    json.dumps(r["desired"]) if r["managed"] else "",
                ]
                for r in rows
            ],
        )

    @staticmethod
    def _now(row: JsonObject) -> str:
        """The current value in words."""
        current = JsonShape.as_object(row.get("current"))
        if current is None:
            return str(row.get("problem") or "unavailable")
        if not current.get("recognised"):
            return f"unrecognised {json.dumps(current.get('raw'))}"
        if current.get("present"):
            return json.dumps(current.get("value"))
        value = current.get("value")
        return (
            "not configured"
            if value is None
            else f"{json.dumps(value)} (Windows default)"
        )

    def selected(self) -> JsonObject | None:
        """The row selected in the table."""
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 2)
        setting_id = "" if item is None else item.text()
        return next((r for r in self.rows if r["id"] == setting_id), None)

    def select(self) -> None:
        """Show the selected setting in the detail panel."""
        row = self.selected()
        if row is None:
            return
        spec = JsonShape.as_object(row.get("spec")) or {}
        self.d_title.setText(str(row["title"]))
        self.d_summary.setText(str(row["summary"]))
        self.d_current.setText(self._now(row))
        self.value.clear()
        choices = {
            "bool": ["true", "false"],
            "choice": [str(c) for c in JsonShape.as_list(spec.get("enum")) or []],
        }
        self.value.addItems(["null", *choices.get(str(spec.get("kind")), [])])
        if row["managed"]:
            self.value.setCurrentText(json.dumps(row["desired"]).strip('"'))
        facts = [
            f"Location: {row['target']}",
            f"Values: {spec.get('describe', '')}",
            "Needs administrator rights" if row["requires_admin"] else "",
            f"Risk: {row['risk']}" if row["risk"] != "low" else "",
            "Undocumented: Windows may ignore or reset it"
            if row.get("undocumented")
            else "",
            f"No undo: {row['recovery']}" if not row.get("reversible", True) else "",
            str(row.get("details") or ""),
        ]
        self.d_facts.setText("\n".join(f for f in facts if f))
        self.apply.setEnabled(bool(row["managed"]))
        self.unmanage.setEnabled(bool(row["managed"]))
        self.recommended.setEnabled(row.get("recommended") is not None)

    def save_value(self) -> None:
        """Record the desired value in the config."""
        row = self.selected()
        if row is None:
            return
        text = self.value.currentText()
        machine = self.app.machine()

        def work() -> object:
            value = self.app.service.parse_value(str(row["id"]), text)
            self.app.service.set_desired(str(row["id"]), value, machine=machine)
            return value

        self.app.run(
            work,
            lambda v: self.app.dialogs.notice(
                f"{row['title']}: will be {json.dumps(v)}"
            ),
            refresh=True,
        )

    def apply_one(self) -> None:
        """Apply the selected setting now."""
        row = self.selected()
        if row is not None:
            setting_id = str(row["id"])
            self.app.run(
                lambda: {
                    "findings": [self.app.service.apply_now(setting_id).to_dict()],
                    "counts": {},
                },
                self._report("Apply results"),
                refresh=True,
            )

    def unmanage_one(self) -> None:
        """Stop managing the selected setting."""
        row = self.selected()
        if row is not None:
            setting_id, machine = str(row["id"]), self.app.machine()
            self.app.run(
                lambda: self.app.service.unset([setting_id], machine=machine),
                lambda _r: self.app.dialogs.notice(
                    f"{row['title']} is no longer managed"
                ),
                refresh=True,
            )

    def use_recommended(self) -> None:
        """Choose the recommended value."""
        row = self.selected()
        if row is not None:
            self.value.setCurrentText(json.dumps(row["recommended"]).strip('"'))
            self.save_value()

    def doctor(self, *, fix: bool, only: list[str] | None = None) -> None:
        """Check or repair the shown managed settings (all when ``only`` is empty)."""
        ids = (
            only
            if only is not None
            else [str(r["id"]) for r in self.visible() if r["managed"]]
        )
        self.app.run(
            lambda: self.app.service.doctor(fix=fix, only=ids).to_dict(),
            self._report("Repair results" if fix else "Check results"),
            refresh=fix,
        )

    def capture_values(self) -> None:
        """Copy current values for the shown settings into the config."""
        filtered = bool(self.search.text() or self.category.currentData())
        ids = [str(r["id"]) for r in self.visible()] if filtered else []
        defaults, machine = self.capture_defaults.isChecked(), self.app.machine()
        self.app.run(
            lambda: self.app.service.capture(
                ids, include_defaults=defaults, machine=machine
            ),
            lambda c: self.app.dialogs.notice(
                f"Captured {len(JsonShape.as_object(c) or {})} value(s)"
            ),
            refresh=True,
        )

    def _report(self, title: str):  # noqa: ANN202 - returns a callback
        """A callback that shows a report."""
        return lambda report: self.app.dialogs.report(
            title, JsonShape.as_object(report) or {}
        )


class PresetsPage(Page):
    """Review, add, and apply presets."""

    def __init__(self, app: AppContext) -> None:
        super().__init__(
            app,
            "page-presets",
            "Presets",
            "Curated sets of values. Add writes them into your config; "
            "add and repair also applies them.",
        )
        self.presets: list[JsonObject] = []
        self.list = QListWidget()
        self.list.setObjectName("presets")
        self.list.setAccessibleName("Presets")
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.values = Build.table("preset-values", ["Setting", "Value", "Notes"])
        self.notes = Build.label("", "muted", "preset-notes")
        self.add = Build.button("preset-add", "Add to config")
        self.add_machine = Build.button("preset-add-machine", "This machine only")
        self.apply = Build.button(
            "preset-apply", "Add and repair", primary=True, admin=True
        )
        row = QHBoxLayout()
        row.addWidget(self.list, 1)
        right = QVBoxLayout()
        right.addWidget(self.values, 1)
        right.addWidget(self.notes)
        right.addLayout(Build.row(self.add_machine, self.add, self.apply))
        row.addLayout(right, 3)
        self.layout_.addLayout(row, 1)
        self.list.currentRowChanged.connect(self.show_preset)
        self.add.clicked.connect(
            lambda: self.add_preset(machine=self.app.machine(), apply=False)
        )
        self.add_machine.clicked.connect(
            lambda: self.add_preset(machine=True, apply=False)
        )
        self.apply.clicked.connect(
            lambda: self.add_preset(machine=self.app.machine(), apply=True)
        )

    @override
    def reload(self) -> None:
        """Load presets."""
        self.app.run(self.app.service.presets, self._loaded)

    def _loaded(self, presets: object) -> None:
        """Show the presets."""
        self.presets = [
            JsonShape.as_object(p) or {} for p in JsonShape.as_list(presets) or []
        ]
        self.list.clear()
        for preset in self.presets:
            self.list.addItem(QListWidgetItem(str(preset["title"])))
        if self.presets:
            self.list.setCurrentRow(0)

    def current(self) -> JsonObject | None:
        """The selected preset."""
        index = self.list.currentRow()
        return self.presets[index] if 0 <= index < len(self.presets) else None

    def show_preset(self) -> None:
        """Show the selected preset's values and notes."""
        preset = self.current()
        if preset is None:
            return
        items = [
            JsonShape.as_object(i) or {}
            for i in JsonShape.as_list(preset.get("settings")) or []
        ]
        flags = {"requires_admin": "admin", "undocumented": "undocumented"}
        rows = []
        for item in items:
            marks = [label for key, label in flags.items() if item.get(key)]
            if item.get("reversible") is False:
                marks.append("no undo")
            rows.append([str(item["id"]), json.dumps(item["value"]), ", ".join(marks)])
        Build.fill(self.values, rows)
        self.notes.setText(
            "\n".join(str(n) for n in JsonShape.as_list(preset.get("notes")) or [])
        )

    def add_preset(self, *, machine: bool, apply: bool) -> None:
        """Add the selected preset; with apply, repair it (elevated when needed)."""
        preset = self.current()
        if preset is None:
            return
        name = str(preset["name"])
        if apply and not self.app.admin:
            self.app.elevated(
                "add_preset",
                lambda r: self.app.dialogs.report(
                    "Repair results", JsonShape.as_object(r) or {}
                ),
                name=name,
                machine=machine,
            )
            return

        def work() -> object:
            values = self.app.service.add_preset(name, machine=machine)
            return (
                self.app.service.doctor(fix=True, only=sorted(values)).to_dict()
                if apply
                else values
            )

        def done(result: object) -> None:
            if apply:
                self.app.dialogs.report(
                    "Repair results", JsonShape.as_object(result) or {}
                )
            else:
                self.app.dialogs.notice(
                    f"Added {len(JsonShape.as_object(result) or {})} value(s) "
                    f"from {preset['title']}"
                )

        self.app.run(work, done, refresh=True)


class ShellPage(Page):
    """The context-menu and shell-extension manager."""

    def __init__(self, app: AppContext) -> None:
        super().__init__(
            app,
            "page-shell",
            "Context menu",
            "Context-menu items and shell extensions. Stayset hides or blocks "
            "them with documented switches and puts them back on undo.",
        )
        self.rows: list[JsonObject] = []
        self.search = Build.line("shell-search", "Search entries")
        self.kind = Build.combo(
            "shell-kind",
            [
                (ALL, "Every kind"),
                *((k.value, k.value.replace("-", " ")) for k in ShellKind),
            ],
            "Kind",
        )
        self.scope = Build.combo(
            "shell-scope",
            [(ALL, "Every scope"), *((s.value, s.value) for s in ShellScope)],
            "Scope",
        )
        self.status = Build.combo(
            "shell-status",
            [
                (ALL, "Any status"),
                ("enabled", "Enabled"),
                ("disabled", "Disabled"),
                ("read-only", "Read-only"),
            ],
            "Status",
        )
        self.app_filter = Build.line("shell-app", "Owning app")
        self.deep = Build.check("shell-deep", "Every file type")
        self.signatures = Build.check("shell-signatures", "Check signatures")
        self.refresh = Build.button("shell-refresh", "Rescan")
        self.apply_now = Build.check("shell-apply", "Apply now", checked=True)
        self.disable = Build.button("shell-disable", "Disable selected", admin=True)
        self.enable = Build.button("shell-enable", "Enable selected", admin=True)
        self.details = Build.button("shell-details", "Details")
        self.restart = Build.button(
            "shell-restart", "Restart Explorer", tip="Closes File Explorer windows"
        )
        self.count = Build.label("", "muted", "shell-count")
        self.table = Build.table(
            "shell-table", ["Entry", "Kind", "Scope", "App", "Status", "Id"]
        )
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.layout_.addLayout(
            Build.row(
                self.search,
                self.kind,
                self.scope,
                self.status,
                self.app_filter,
                stretch=False,
            )
        )
        self.layout_.addLayout(Build.row(self.deep, self.signatures, self.refresh))
        self.layout_.addLayout(
            Build.row(
                self.count,
                self.apply_now,
                self.disable,
                self.enable,
                self.details,
                self.restart,
            )
        )
        self.layout_.addWidget(self.table, 1)
        for combo in (self.kind, self.scope, self.status):
            combo.currentIndexChanged.connect(self.reload)
        for box in (self.deep, self.signatures):
            box.toggled.connect(self.reload)
        self.search.returnPressed.connect(self.reload)
        self.app_filter.returnPressed.connect(self.reload)
        self.refresh.clicked.connect(lambda: self.reload(refresh=True))
        self.disable.clicked.connect(lambda: self.toggle("disabled"))
        self.enable.clicked.connect(lambda: self.toggle("enabled"))
        self.details.clicked.connect(self.show_details)
        self.table.doubleClicked.connect(self.show_details)
        self.restart.clicked.connect(self.restart_explorer)

    @override
    def reload(self, *, refresh: bool = False) -> None:
        """Scan with the current facets."""
        filters = ShellFilter(
            self.search.text(),
            self.kind.currentData(),
            self.scope.currentData(),
            self.status.currentData(),
            self.app_filter.text(),
        )
        deep, signatures = self.deep.isChecked(), self.signatures.isChecked()
        self.count.setText("Scanning…")
        self.app.run(
            lambda: self.app.service.shell_entries(
                filters, deep=deep, signatures=signatures, refresh=refresh
            ),
            self._loaded,
        )

    def _loaded(self, rows: object) -> None:
        """Show the entries."""
        self.rows = [
            JsonShape.as_object(r) or {} for r in JsonShape.as_list(rows) or []
        ]
        counts = {
            s: sum(1 for r in self.rows if r["status"] == s)
            for s in ("enabled", "disabled", "read-only")
        }
        self.count.setText(
            f"{len(self.rows)} entries · {counts['enabled']} enabled · "
            f"{counts['disabled']} disabled · {counts['read-only']} read-only"
        )
        Build.fill(
            self.table,
            [
                [
                    str(r["title"]),
                    str(r["kind"]),
                    str(r["scope"]),
                    str(r["app"]),
                    str(r["status"]),
                    str(r["key"]),
                ]
                for r in self.rows
            ],
        )

    def chosen(self) -> list[JsonObject]:
        """Selected, toggleable rows."""
        indexes = {i.row() for i in self.table.selectionModel().selectedRows()}
        return [self.rows[i] for i in sorted(indexes) if self.rows[i].get("toggleable")]

    def toggle(self, value: str) -> None:
        """Enable or disable the selection; apply now if chosen (elevated if needed)."""
        keys = [str(r["key"]) for r in self.chosen()]
        if not keys:
            self.app.dialogs.notice("Select one or more toggleable entries first")
            return
        machine, deep, apply = (
            self.app.machine(),
            self.deep.isChecked(),
            self.apply_now.isChecked(),
        )
        needs_admin = any(r.get("requires_admin") for r in self.chosen())
        if apply and needs_admin and not self.app.admin:
            self.app.elevated(
                "shell_apply",
                lambda r: self.app.dialogs.report(
                    "Repair results", JsonShape.as_object(r) or {}
                ),
                patterns=keys,
                value=value,
                machine=machine,
                deep=deep,
            )
            return

        def work() -> object:
            ids = self.app.service.shell_set(keys, value, machine=machine, deep=deep)
            return (
                self.app.service.doctor(fix=True, only=ids).to_dict() if apply else ids
            )

        def done(result: object) -> None:
            if apply:
                self.app.dialogs.report(
                    "Repair results", JsonShape.as_object(result) or {}
                )
            else:
                self.app.dialogs.notice(
                    f"{len(keys)} entries set to {value}; repair to apply"
                )

        self.app.run(work, done, refresh=True)

    def show_details(self) -> None:
        """Show one entry with its signature."""
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        key, deep = str(self.rows[rows[0].row()]["key"]), self.deep.isChecked()
        self.app.run(
            lambda: self.app.service.shell_entry(key, deep=deep),
            lambda r: self.app.dialogs.text(
                "Shell entry", json.dumps(r, indent=2), "shell-detail"
            ),
        )

    def restart_explorer(self) -> None:
        """Restart File Explorer."""
        self.app.run(
            lambda: self.app.service.restart_explorer().to_dict(),
            lambda o: self.app.dialogs.notice(
                f"Explorer restart: {(JsonShape.as_object(o) or {}).get('status')}"
            ),
        )


class CleanupPage(Page):
    """Clean-up jobs, bulk uninstall, and past runs."""

    def __init__(self, app: AppContext) -> None:
        super().__init__(
            app,
            "page-cleanup",
            "Clean-up",
            "Preview first, then run. Files go to quarantine; irreversible "
            "steps ask you to type the plan id.",
        )
        self.plans: list[Plan] = []
        tabs = QTabWidget()
        tabs.setObjectName("cleanup-tabs")
        tabs.addTab(self._jobs_tab(), "Jobs")
        tabs.addTab(self._apps_tab(), "Uninstall apps")
        tabs.addTab(self._runs_tab(), "Runs and quarantine")
        self.layout_.addWidget(tabs, 1)

    def _jobs_tab(self) -> QWidget:
        """Job selection, options, preview, and run."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.jobs = QListWidget()
        self.jobs.setObjectName("cleanup-jobs")
        self.profile = Build.combo("cleanup-profile", [(ALL, "No profile")], "Profile")
        self.min_age = QSpinBox()
        self.min_age.setObjectName("cleanup-min-age")
        self.min_age.setRange(-1, 3650)
        self.min_age.setSpecialValueText("Job default")
        self.min_age.setValue(-1)
        self.min_age.setAccessibleName("Minimum age in days")
        self.delete = Build.check(
            "cleanup-delete", "Delete permanently (no quarantine)"
        )
        self.preview = Build.button("cleanup-preview", "Preview", primary=True)
        self.run_jobs = Build.button("cleanup-run", "Run", admin=True)
        self.cancel = Build.button("cleanup-cancel", "Cancel")
        self.tree = QTreeWidget()
        self.tree.setObjectName("cleanup-plan")
        self.tree.setHeaderLabels(["Item", "Size", "Removal"])
        layout.addWidget(self.jobs)
        layout.addLayout(
            Build.row(
                Build.label("Profile"),
                self.profile,
                Build.label("Min age"),
                self.min_age,
                self.delete,
            )
        )
        layout.addLayout(Build.row(self.preview, self.run_jobs, self.cancel))
        layout.addWidget(self.tree, 1)
        self.preview.clicked.connect(self.preview_jobs)
        self.run_jobs.clicked.connect(self.run_selected)
        self.cancel.clicked.connect(self.app.service.cleanup_cancel)
        return tab

    def _apps_tab(self) -> QWidget:
        """The installed-app list and uninstall."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.app_search = Build.line("apps-search", "Search apps")
        self.protected = Build.check("apps-protected", "Show protected apps")
        self.no_restore = Build.check(
            "apps-no-restore-point", "Skip the restore point (not recommended)"
        )
        self.uninstall = Build.button(
            "apps-uninstall", "Uninstall selected", primary=True, admin=True
        )
        self.apps = Build.table(
            "apps", ["App", "Version", "Publisher", "Size", "Protected", "Id"]
        )
        self.apps.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.app_rows: list[JsonObject] = []
        layout.addLayout(
            Build.row(self.app_search, self.protected, self.no_restore, self.uninstall)
        )
        layout.addWidget(self.apps, 1)
        self.app_search.textChanged.connect(self.render_apps)
        self.protected.toggled.connect(self.render_apps)
        self.uninstall.clicked.connect(self.uninstall_selected)
        return tab

    def _runs_tab(self) -> QWidget:
        """Past runs, restore, and purge."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.runs = Build.table(
            "cleanup-runs", ["Run", "Jobs", "Done", "Failed", "In quarantine"]
        )
        self.restore = Build.button("cleanup-restore", "Restore selected run")
        self.purge_days = QSpinBox()
        self.purge_days.setObjectName("cleanup-purge-days")
        self.purge_days.setRange(0, 3650)
        self.purge_days.setValue(7)
        self.purge_days.setAccessibleName("Purge runs older than days")
        self.purge = Build.button("cleanup-purge", "Purge older runs")
        layout.addWidget(self.runs, 1)
        layout.addLayout(
            Build.row(
                self.restore,
                Build.label("Older than (days)"),
                self.purge_days,
                self.purge,
            )
        )
        self.restore.clicked.connect(self.restore_run)
        self.purge.clicked.connect(self.purge_runs)
        return tab

    @override
    def reload(self) -> None:
        """Load jobs, profiles, apps, and runs."""
        self.app.run(self.app.service.cleanup_jobs, self._jobs_loaded)
        self.app.run(
            lambda: [a.to_dict() for a in self.app.service.apps()], self._apps_loaded
        )
        self.app.run(self.app.service.cleanup_runs, self._runs_loaded)
        self.app.run(
            lambda: sorted(self.app.service.resolve().cleanup_profiles),
            self._profiles_loaded,
        )

    def _jobs_loaded(self, jobs: object) -> None:
        """Show jobs as check boxes."""
        self.jobs.clear()
        for job in jobs if isinstance(jobs, list) else []:
            text = f"{job.title} ({job.id})" + (
                "  [irreversible]" if job.irreversible else ""
            )
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, job.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.jobs.addItem(item)

    def _profiles_loaded(self, names: object) -> None:
        """Offer configured profiles."""
        self.profile.clear()
        self.profile.addItem("No profile", ALL)
        for name in JsonShape.as_list(names) or []:
            self.profile.addItem(str(name), str(name))

    def selection(self) -> tuple[list[str], PlanOptions]:
        """Chosen jobs and options (a profile wins over check boxes)."""
        profile = self.profile.currentData()
        age = None if self.min_age.value() < 0 else self.min_age.value()
        if profile:
            jobs, options = self.app.service.cleanup_profile(str(profile))
            return jobs, PlanOptions(
                age if age is not None else options.min_age_days,
                options.delete or self.delete.isChecked(),
            )
        jobs = [
            str(self.jobs.item(i).data(Qt.ItemDataRole.UserRole))
            for i in range(self.jobs.count())
            if self.jobs.item(i).checkState() == Qt.CheckState.Checked
        ]
        return jobs, PlanOptions(age, self.delete.isChecked())

    def preview_jobs(self) -> None:
        """Plan the chosen jobs and show every job's items."""
        jobs, options = self.selection()
        if not jobs:
            self.app.dialogs.notice("Choose jobs or a profile first")
            return
        self.app.run(
            lambda: self.app.service.cleanup_plan(jobs, options), self._previewed
        )

    def _previewed(self, plans: object) -> None:
        """Show plans in the tree."""
        self.plans = [
            p for p in (plans if isinstance(plans, list) else []) if isinstance(p, Plan)
        ]
        self.tree.clear()
        for plan in self.plans:
            mode = "irreversible" if plan.irreversible else "quarantine"
            top = QTreeWidgetItem(
                [
                    f"{plan.job.title}: {len(plan.items)} item(s), plan {plan.plan_id}",
                    Sizes.human(plan.total),
                    mode,
                ]
            )
            for item in sorted(plan.items, key=lambda i: i.size or 0, reverse=True)[
                :200
            ]:
                top.addChild(
                    QTreeWidgetItem(
                        [
                            item.description,
                            "" if item.size is None else Sizes.human(item.size),
                            item.removal.value,
                        ]
                    )
                )
            for skipped in plan.skipped[:50]:
                top.addChild(
                    QTreeWidgetItem(
                        [f"skipped: {skipped.description}", "", skipped.reason]
                    )
                )
            for warning in plan.warnings:
                top.addChild(QTreeWidgetItem([f"! {warning}", "", ""]))
            self.tree.addTopLevelItem(top)
            top.setExpanded(len(self.plans) == 1)

    def run_selected(self) -> None:
        """Confirm each plan, then run (elevated when a job needs it)."""
        jobs, options = self.selection()
        if not jobs:
            self.app.dialogs.notice("Choose jobs or a profile first")
            return
        plans = [p for p in self.app.service.cleanup_plan(jobs, options) if p.items]
        if not plans:
            self.app.dialogs.notice("Nothing to clean up")
            return
        ids: set[str] = set()
        for plan in plans:
            typed = plan.confirmation is Confirmation.TYPED
            summary = (
                f"{plan.job.title}: {len(plan.items)} item(s), "
                f"{Sizes.human(plan.total)}. {plan.job.recovery}"
            )
            if not self.app.dialogs.confirm(
                "Run clean-up", summary, plan.plan_id, typed=typed
            ):
                return
            ids.add(plan.plan_id)
        needs_admin = any(p.job.requires_admin for p in plans)
        if needs_admin and not self.app.admin:
            self.app.elevated(
                "cleanup_run",
                self._ran,
                jobs=jobs,
                min_age_days=options.min_age_days,
                delete=options.delete,
                yes=True,
                plan_ids=sorted(ids),
            )
            return
        consent = Consent(yes=True, plan_ids=frozenset(ids))
        self.app.run(
            lambda: [
                r.to_dict()
                for r in self.app.service.cleanup_run(jobs, options, consent)
            ],
            self._ran,
            refresh=True,
        )

    def _ran(self, reports: object) -> None:
        """Summarize run results."""
        lines = []
        for report in JsonShape.as_list(reports) or []:
            r = JsonShape.as_object(report) or {}
            counts = JsonShape.as_object(r.get("counts")) or {}
            lines.append(
                f"{r.get('job')}: {counts.get('done', 0)} done, "
                f"{counts.get('skipped', 0)} skipped, {counts.get('failed', 0)} "
                f"failed, {Sizes.human(int(str(r.get('freed', 0))))} freed"
            )
        self.app.dialogs.text(
            "Clean-up results", "\n".join(lines) or "Nothing ran", "cleanup-results"
        )

    def _apps_loaded(self, apps: object) -> None:
        """Keep and show apps."""
        self.app_rows = [
            JsonShape.as_object(a) or {} for a in JsonShape.as_list(apps) or []
        ]
        self.render_apps()

    def render_apps(self) -> None:
        """Fill the app table with the filter applied."""
        words = self.app_search.text().lower().split()
        self.shown_apps = [
            a
            for a in self.app_rows
            if (self.protected.isChecked() or not a["protected"])
            and all(w in f"{a['name']} {a['publisher']}".lower() for w in words)
        ]
        Build.fill(
            self.apps,
            [
                [
                    str(a["name"]),
                    str(a["version"]),
                    str(a["publisher"]),
                    "" if a["size"] is None else Sizes.human(int(str(a["size"]))),
                    str(a["protected"]),
                    str(a["id"]),
                ]
                for a in self.shown_apps
            ],
        )

    def uninstall_selected(self) -> None:
        """Preview, confirm by typing, then uninstall (elevated)."""
        indexes = sorted({i.row() for i in self.apps.selectionModel().selectedRows()})
        ids = [str(self.shown_apps[i]["id"]) for i in indexes]
        if not ids:
            self.app.dialogs.notice("Select apps first")
            return
        plan = self.app.service.uninstall_plan(ids)
        if not plan.items:
            self.app.dialogs.notice("Every selected app is protected")
            return
        names = ", ".join(i.description for i in plan.items)
        summary = (
            f"Uninstall {len(plan.items)} app(s): {names}. "
            "A System Restore point is created first."
        )
        if not self.app.dialogs.confirm(
            "Uninstall apps", summary, plan.plan_id, typed=True
        ):
            return
        args = {
            "ids": ids,
            "plan_ids": [plan.plan_id],
            "no_restore_point": self.no_restore.isChecked(),
        }
        if not self.app.admin:
            self.app.elevated("uninstall", lambda r: self._ran([r]), **args)
            return
        consent = Consent(plan_ids=frozenset({plan.plan_id}))
        restore = not self.no_restore.isChecked()
        self.app.run(
            lambda: [
                self.app.service.uninstall(
                    ids, consent, restore_point=restore
                ).to_dict()
            ],
            self._ran,
            refresh=True,
        )

    def _runs_loaded(self, runs: object) -> None:
        """Show past runs."""
        self.run_rows = [
            JsonShape.as_object(r) or {} for r in JsonShape.as_list(runs) or []
        ]
        Build.fill(
            self.runs,
            [
                [
                    str(r["run"]),
                    ", ".join(map(str, JsonShape.as_list(r.get("jobs")) or [])),
                    str(r["done"]),
                    str(r["failed"]),
                    str(r["quarantined"]),
                ]
                for r in self.run_rows
            ],
        )

    def restore_run(self) -> None:
        """Put the selected run's quarantined files back."""
        rows = self.runs.selectionModel().selectedRows()
        if not rows:
            self.app.dialogs.notice("Select a run first")
            return
        run = str(self.run_rows[rows[0].row()]["run"])
        self.app.run(
            lambda: self.app.service.cleanup_restore(run),
            lambda p: self.app.dialogs.notice(
                f"Restored run {run}"
                + (f" with {len(JsonShape.as_list(p) or [])} problem(s)" if p else "")
            ),
            refresh=True,
        )

    def purge_runs(self) -> None:
        """Delete old quarantined runs."""
        days = self.purge_days.value()
        self.app.run(
            lambda: self.app.service.cleanup_purge(days),
            lambda p: self.app.dialogs.notice(
                f"Purged {len(JsonShape.as_list(p) or [])} run(s)"
            ),
            refresh=True,
        )


class SafetyPage(Page):
    """Back up before a change; verify after it."""

    def __init__(self, app: AppContext) -> None:
        super().__init__(
            app,
            "page-safety",
            "Backup and verify",
            "Save what the next repair would change, and check the result afterwards.",
        )
        backup = QGroupBox("Back up before a change")
        form = QFormLayout(backup)
        self.to = Build.line("backup-to", "Default: a dated folder")
        self.name = Build.line("backup-name", "Name")
        self.name.setText("stayset")
        self.only = Build.line("backup-only", "ids or patterns, e.g. ai.*")
        self.all = Build.check(
            "backup-all", "Every managed setting, not only what would change"
        )
        self.run_backup = Build.button("backup-run", "Back up", primary=True)
        self.backup_result = Build.label("", "muted", "backup-result")
        for label, widget in (
            ("Folder", self.to),
            ("Name", self.name),
            ("Only", self.only),
        ):
            form.addRow(label, widget)
        form.addRow(self.all)
        form.addRow(self.run_backup)
        form.addRow(self.backup_result)
        verify = QGroupBox("Verify after a change")
        vform = QFormLayout(verify)
        self.v_only = Build.line("verify-only", "ids or patterns")
        self.preset = Build.combo("verify-preset", [(ALL, "None")], "Preset checks")
        self.run_verify = Build.button("verify-run", "Verify", primary=True)
        self.verify_result = Build.label("", name="verify-result")
        vform.addRow("Only", self.v_only)
        vform.addRow("Preset checks", self.preset)
        vform.addRow(self.run_verify)
        vform.addRow(self.verify_result)
        row = QHBoxLayout()
        row.addWidget(backup)
        row.addWidget(verify)
        self.layout_.addLayout(row)
        self.layout_.addStretch(1)
        self.run_backup.clicked.connect(self.backup)
        self.run_verify.clicked.connect(self.verify)

    @override
    def reload(self) -> None:
        """Offer presets for verification."""
        self.app.run(self.app.service.presets, self._presets)

    def _presets(self, presets: object) -> None:
        """Fill the preset choice."""
        self.preset.clear()
        self.preset.addItem("None", ALL)
        for preset in JsonShape.as_list(presets) or []:
            p = JsonShape.as_object(preset) or {}
            self.preset.addItem(str(p["title"]), str(p["name"]))

    def backup(self) -> None:
        """Run a backup."""
        to, name = self.to.text().strip() or None, self.name.text().strip() or "stayset"
        only, include_all = (
            self.only.text().replace(",", " ").split(),
            self.all.isChecked(),
        )
        self.app.run(
            lambda: self.app.service.backup(
                only, to=to, name=name, include_all=include_all
            ).to_dict(),
            self._backed_up,
        )

    def _backed_up(self, report: object) -> None:
        """Say how many settings were saved, and where."""
        r = JsonShape.as_object(report) or {}
        count = len(JsonShape.as_list(r.get("settings")) or [])
        self.backup_result.setText(f"Backed up {count} setting(s) to {r.get('folder')}")

    def verify(self) -> None:
        """Run verification."""
        only, preset = (
            self.v_only.text().replace(",", " ").split(),
            self.preset.currentData() or None,
        )
        self.app.run(
            lambda: self.app.service.verify(only, preset=preset).to_dict(),
            self._verified,
        )

    def _verified(self, report: object) -> None:
        """Show the verdict and each check."""
        r = JsonShape.as_object(report) or {}
        lines = ["Verified." if r.get("healthy") else "Problems remain."]
        marks = {True: "✓", False: "✗", None: "·"}
        for probe in JsonShape.as_list(r.get("probes")) or []:
            p = JsonShape.as_object(probe) or {}
            ok = p.get("ok")
            lines.append(
                f"{marks.get(ok if isinstance(ok, bool) else None)} "
                f"{p.get('description')}: {p.get('detail')}"
            )
        self.verify_result.setText("\n".join(lines))


class HistoryPage(Page):
    """Every run and undo."""

    def __init__(self, app: AppContext) -> None:
        super().__init__(
            app,
            "page-history",
            "History",
            "Every run and what it changed. Undo restores the exact earlier values.",
        )
        self.table = Build.table(
            "history-list", ["Run", "When", "Source", "Changes", "State"]
        )
        self.undo = Build.button("undo", "Undo selected run", admin=True)
        self.layout_.addWidget(self.table, 1)
        self.layout_.addLayout(Build.row(self.undo))
        self.undo.clicked.connect(self.undo_run)
        self.runs: list[JsonObject] = []

    @override
    def reload(self) -> None:
        """Load the journal."""
        self.app.run(
            lambda: [r.to_dict() for r in self.app.service.history()], self._loaded
        )

    def _loaded(self, runs: object) -> None:
        """Show runs."""
        self.runs = [
            JsonShape.as_object(r) or {} for r in JsonShape.as_list(runs) or []
        ]
        Build.fill(
            self.table,
            [
                [
                    str(r["run"]),
                    str(r["ts"]),
                    str(r["source"]),
                    str(len(JsonShape.as_list(r.get("changes")) or [])),
                    "undone" if r.get("undone") else "",
                ]
                for r in self.runs
            ],
        )

    def undo_run(self) -> None:
        """Undo the selected run (elevated when not admin)."""
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.app.dialogs.notice("Select a run first")
            return
        run = str(self.runs[rows[0].row()]["run"])

        def show(report: object) -> None:
            self.app.dialogs.report("Undo results", JsonShape.as_object(report) or {})

        if not self.app.admin:
            self.app.elevated("undo", show, run=run)
            return
        self.app.run(lambda: self.app.service.undo(run).to_dict(), show, refresh=True)


class SetupPage(Page):
    """Config tools, scheduling, the Start-menu shortcut, and administrator rights."""

    def __init__(self, app: AppContext) -> None:
        super().__init__(
            app,
            "page-setup",
            "Setup",
            "Your config file, automatic repair, and how Stayset starts.",
        )
        config = QGroupBox("Config file")
        cl = QVBoxLayout(config)
        self.path = Build.label("", name="config-path")
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.init_empty = Build.button("init-empty", "Create empty")
        self.init_recommended = Build.button(
            "init-recommended", "Create from recommended", primary=True
        )
        self.open = Build.button("config-open", "Open in editor")
        self.validate = Build.button("config-validate", "Validate")
        self.show_config = Build.button("config-show", "Effective settings")
        self.schema = Build.button("config-schema", "JSON Schema")
        cl.addWidget(self.path)
        cl.addLayout(Build.row(self.init_empty, self.init_recommended))
        cl.addLayout(Build.row(self.open, self.validate, self.show_config, self.schema))
        schedule = QGroupBox("Keep applied")
        schedule.setObjectName("schedule")
        sl = QVBoxLayout(schedule)
        self.schedule_status = Build.label("", "muted", "schedule-status")
        self.trigger = Build.combo(
            "schedule-trigger",
            [
                (t.value, "At sign-in" if t is Trigger.LOGON else "Daily")
                for t in Trigger
            ],
            "When to run",
        )
        self.at = QTimeEdit(QTime(9, 0))
        self.at.setObjectName("schedule-at")
        self.at.setAccessibleName("Time for daily runs")
        self.at.setDisplayFormat("HH:mm")
        self.toggle_schedule = Build.button("schedule-toggle", "Turn on", admin=True)
        sl.addWidget(self.schedule_status)
        sl.addLayout(Build.row(self.trigger, self.at, self.toggle_schedule))
        app_box = QGroupBox("App")
        al = QVBoxLayout(app_box)
        self.version = Build.label("", "muted", "app-version")
        self.shortcut_status = Build.label("", "muted", "shortcut-status")
        self.shortcut = Build.button("shortcut-toggle", "Add to Start menu")
        self.elevate = Build.button("elevate", "Restart as administrator", admin=True)
        self.quit = Build.button("quit", "Quit")
        al.addWidget(self.version)
        al.addWidget(self.shortcut_status)
        al.addLayout(Build.row(self.shortcut, self.elevate, self.quit))
        for box in (config, schedule, app_box):
            self.layout_.addWidget(box)
        self.layout_.addStretch(1)
        self.init_empty.clicked.connect(lambda: self.init(recommended=False))
        self.init_recommended.clicked.connect(lambda: self.init(recommended=True))
        self.open.clicked.connect(
            lambda: self.app.run(
                self.app.service.open_config,
                lambda p: self.app.dialogs.notice(f"Opened {p}"),
            )
        )
        self.validate.clicked.connect(self.validate_config)
        self.show_config.clicked.connect(self.effective)
        self.schema.clicked.connect(
            lambda: self.app.run(
                self.app.service.schema,
                lambda s: self.app.dialogs.text(
                    "JSON Schema", json.dumps(s, indent=2), "config-schema-view"
                ),
            )
        )
        self.toggle_schedule.clicked.connect(self.toggle_task)
        self.shortcut.clicked.connect(self.toggle_shortcut)
        self.trigger.currentIndexChanged.connect(
            lambda: self.at.setVisible(
                self.trigger.currentData() == Trigger.DAILY.value
            )
        )
        self.at.setVisible(False)

    @override
    def reload(self) -> None:
        """Load paths, schedule, shortcut, and version."""
        self.app.run(self._facts, self._loaded)

    def _facts(self) -> object:
        """Everything the page shows."""
        service = self.app.service
        return {
            "summary": service.summary(),
            "schedule": service.schedule_status().to_dict(),
            "shortcut": service.shortcut_status(),
        }

    def _loaded(self, facts: object) -> None:
        """Show the facts."""
        f = JsonShape.as_object(facts) or {}
        summary = JsonShape.as_object(f.get("summary")) or {}
        schedule = JsonShape.as_object(f.get("schedule")) or {}
        shortcut = JsonShape.as_object(f.get("shortcut")) or {}
        self.path.setText(str(summary.get("config")))
        self.version.setText(f"Version {summary.get('version')}")
        installed = schedule.get("installed") is True
        self.schedule_status.setText(
            "On: repairs run automatically."
            if installed
            else f"Off ({schedule.get('detail') or 'not installed'})"
        )
        self.toggle_schedule.setText("Turn off" if installed else "Turn on")
        self.toggle_schedule.setProperty("installed", installed)
        self.shortcut_status.setText(
            f"In the Start menu: {shortcut.get('path')}"
            if shortcut.get("installed")
            else "Not in the Start menu."
        )
        self.shortcut.setText(
            "Remove from Start menu"
            if shortcut.get("installed")
            else "Add to Start menu"
        )
        self.shortcut.setProperty("installed", shortcut.get("installed") is True)

    def init(self, *, recommended: bool) -> None:
        """Create the config file."""
        self.app.run(
            lambda: self.app.service.init(recommended=recommended),
            lambda p: self.app.dialogs.notice(f"Created {p}"),
            refresh=True,
        )

    def validate_config(self) -> None:
        """Check the config."""
        self.app.run(
            self.app.service.validate_config,
            lambda p: self.app.dialogs.text(
                "Config check",
                "\n".join(map(str, JsonShape.as_list(p) or []))
                or "The config is valid.",
                "config-check",
            ),
        )

    def effective(self) -> None:
        """Show the effective settings and where each came from."""

        def work() -> object:
            resolved = self.app.service.resolve()
            return {
                "files": [str(p) for p in resolved.files],
                "settings": resolved.desired,
                "sources": resolved.sources,
            }

        self.app.run(
            work,
            lambda r: self.app.dialogs.text(
                "Effective settings", json.dumps(r, indent=2), "config-show-view"
            ),
        )

    def toggle_task(self) -> None:
        """Install or remove the scheduled task (elevated when needed)."""
        installed = self.toggle_schedule.property("installed") is True
        trigger, at = self.trigger.currentData(), self.at.time().toString("HH:mm")
        args: dict[str, object] = (
            {"action": "remove"}
            if installed
            else {"action": "install", "trigger": trigger, "at": at}
        )
        if not self.app.admin:
            self.app.elevated(
                "schedule",
                lambda r: self.app.dialogs.notice(
                    str((JsonShape.as_object(r) or {}).get("message"))
                ),
                **args,
            )
            return

        def work() -> object:
            if installed:
                self.app.service.unschedule()
                return "Scheduled task removed"
            return self.app.service.schedule(Trigger(str(trigger)), at)

        self.app.run(work, lambda m: self.app.dialogs.notice(str(m)), refresh=True)

    def toggle_shortcut(self) -> None:
        """Add or remove the Start-menu shortcut."""
        installed = self.shortcut.property("installed") is True
        work = (
            self.app.service.shortcut_remove
            if installed
            else self.app.service.shortcut_install
        )
        self.app.run(
            work,
            lambda _r: self.app.dialogs.notice(
                "Removed from the Start menu"
                if installed
                else "Added to the Start menu"
            ),
            refresh=True,
        )


EDITOR_TYPES: Final = (QLineEdit, QComboBox)
