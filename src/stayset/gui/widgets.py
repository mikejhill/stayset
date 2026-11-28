"""Small widget builders and the dialogs every page shares."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from stayset.values import JsonObject, JsonShape

RESTART_TEXT = {
    "app": "restart the affected apps",
    "explorer": "restart File Explorer",
    "sign-out": "sign out and back in",
    "reboot": "restart Windows",
}
ACTION_VERBS = {
    "pending": "Will",
    "done": "Done:",
    "skipped": "Skipped:",
    "failed": "Failed:",
}


class Build:
    """Named, accessible widgets: every control has an objectName for tests."""

    @staticmethod
    def button(
        name: str,
        text: str,
        *,
        primary: bool = False,
        admin: bool = False,
        tip: str = "",
    ) -> QPushButton:
        """A push button; admin actions carry the Windows shield."""
        button = QPushButton(text)
        button.setObjectName(name)
        button.setAccessibleName(text)
        if primary:
            button.setProperty("primary", "true")
        if admin:
            shield = QApplication.style().standardIcon(
                QStyle.StandardPixmap.SP_VistaShield
            )
            button.setIcon(shield)
            tip = (tip + " " if tip else "") + "May ask for administrator rights."
        if tip:
            button.setToolTip(tip)
        return button

    @staticmethod
    def label(text: str = "", role: str = "", name: str = "") -> QLabel:
        """A label with an optional style role."""
        label = QLabel(text)
        label.setWordWrap(True)
        if role:
            label.setProperty("role", role)
        if name:
            label.setObjectName(name)
        return label

    @staticmethod
    def line(name: str, placeholder: str = "") -> QLineEdit:
        """A text field."""
        field = QLineEdit()
        field.setObjectName(name)
        field.setPlaceholderText(placeholder)
        field.setAccessibleName(placeholder or name)
        field.setClearButtonEnabled(True)
        return field

    @staticmethod
    def combo(name: str, items: Sequence[tuple[str, str]], label: str) -> QComboBox:
        """A drop-down of ``(data, text)`` pairs."""
        combo = QComboBox()
        combo.setObjectName(name)
        combo.setAccessibleName(label)
        for data, text in items:
            combo.addItem(text, data)
        return combo

    @staticmethod
    def check(name: str, text: str, *, checked: bool = False) -> QCheckBox:
        """A check box."""
        box = QCheckBox(text)
        box.setObjectName(name)
        box.setChecked(checked)
        return box

    @staticmethod
    def table(name: str, headers: Sequence[str]) -> QTableWidget:
        """A read-only, row-selecting table."""
        table = QTableWidget(0, len(headers))
        table.setObjectName(name)
        table.setAccessibleName(name.replace("-", " "))
        table.setHorizontalHeaderLabels(list(headers))
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.setWordWrap(False)
        table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive
        )
        table.horizontalHeader().setStretchLastSection(True)
        return table

    @staticmethod
    def fill(table: QTableWidget, rows: Sequence[Sequence[str]]) -> None:
        """Replace a table's rows with text cells, then fit the columns."""
        table.setUpdatesEnabled(False)
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                table.setItem(r, c, item)
        table.resizeColumnsToContents()
        for column in range(table.columnCount() - 1):
            table.setColumnWidth(column, min(table.columnWidth(column), 320))
        table.setUpdatesEnabled(True)

    @staticmethod
    def row(*widgets: QWidget, stretch: bool = True) -> QHBoxLayout:
        """A horizontal row of widgets."""
        layout = QHBoxLayout()
        for widget in widgets:
            layout.addWidget(widget)
        if stretch:
            layout.addStretch(1)
        return layout


class ReportDialog(QDialog):
    """Doctor and undo results: counts, restart, actions, and each finding."""

    def __init__(
        self,
        title: str,
        report: JsonObject,
        elevate: Callable[[list[str]], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("report")
        self.setWindowTitle(title)
        self.resize(820, 520)
        layout = QVBoxLayout(self)
        counts = JsonShape.as_object(report.get("counts")) or {}
        summary = (
            " · ".join(f"{n} {k}" for k, n in counts.items() if n)
            or "Nothing managed yet"
        )
        layout.addWidget(Build.label(summary, "heading", "report-counts"))
        restarts = JsonShape.as_list(report.get("restarts")) or []
        if restarts:
            text = RESTART_TEXT.get(str(restarts[0]), str(restarts[0]))
            layout.addWidget(Build.label(f"To finish: {text}.", name="restart"))
        actions = [
            JsonShape.as_object(a) or {}
            for a in JsonShape.as_list(report.get("actions")) or []
        ]
        if actions:
            lines = [self._action(a) for a in actions]
            layout.addWidget(Build.label("\n".join(lines), name="report-actions"))
        findings = [
            JsonShape.as_object(f) or {}
            for f in JsonShape.as_list(report.get("findings")) or []
        ]
        table = Build.table(
            "report-findings", ["Setting", "Desired", "Result", "Message"]
        )
        Build.fill(
            table,
            [
                [
                    str(f.get("id")),
                    json.dumps(f.get("desired")),
                    str(f.get("status")),
                    str(f.get("message") or ""),
                ]
                for f in findings
            ],
        )
        layout.addWidget(table)
        admin_ids = [
            str(f.get("id")) for f in findings if f.get("status") == "needs-admin"
        ]
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        if admin_ids and elevate is not None:
            finish = Build.button(
                "finish-elevated", "Finish as administrator", primary=True, admin=True
            )
            finish.clicked.connect(lambda: (self.accept(), elevate(admin_ids)))
            buttons.addButton(finish, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _action(action: JsonObject) -> str:
        """One action line."""
        status = str(action.get("status"))
        text = str(action.get("description"))
        if status == "pending":
            return f"Will {text} after the repair."
        message = f" ({action.get('message')})" if action.get("message") else ""
        return f"{ACTION_VERBS.get(status, status)} {text}{message}"


class TextDialog(QDialog):
    """Read-only text, such as JSON or a list of problems."""

    def __init__(
        self, title: str, text: str, name: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.setWindowTitle(title)
        self.resize(720, 520)
        layout = QVBoxLayout(self)
        view = QPlainTextEdit(text)
        view.setObjectName(f"{name}-text")
        view.setReadOnly(True)
        layout.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class ConfirmDialog(QDialog):
    """Asks before a clean-up or uninstall; risky plans need their id typed."""

    def __init__(
        self,
        title: str,
        summary: str,
        plan_id: str,
        *,
        typed: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("confirm")
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        layout.addWidget(Build.label(summary))
        self.field: QLineEdit | None = None
        if typed:
            layout.addWidget(
                Build.label(f"This cannot be undone. Type {plan_id} to continue.")
            )
            self.field = Build.line("confirm-id", plan_id)
            layout.addWidget(self.field)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setObjectName("confirm-ok")
        self._ok.setEnabled(not typed)
        if self.field is not None:
            self.field.textChanged.connect(
                lambda text: self._ok.setEnabled(text.strip() == plan_id)
            )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
