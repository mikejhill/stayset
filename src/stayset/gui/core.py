"""What every page shares: the service, the helper, background tasks, and dialogs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from PySide6.QtWidgets import QMessageBox, QWidget

from stayset.elevation import Helper
from stayset.gui.tasks import Tasks
from stayset.gui.widgets import ConfirmDialog, ReportDialog, TextDialog
from stayset.service import SettingsService
from stayset.values import JsonObject


class Dialogs(Protocol):
    """Every modal interaction, so tests can answer them."""

    def report(self, title: str, report: JsonObject) -> None:
        """Show doctor or undo results."""
        ...

    def text(self, title: str, text: str, name: str) -> None:
        """Show read-only text."""
        ...

    def confirm(self, title: str, summary: str, plan_id: str, *, typed: bool) -> bool:
        """Ask before a clean-up or uninstall."""
        ...

    def notice(self, message: str) -> None:
        """Tell the person something happened."""
        ...

    def error(self, message: str) -> None:
        """Tell the person something failed, and why."""
        ...


class WindowDialogs:
    """Real modal dialogs parented to the main window."""

    def __init__(self) -> None:
        self.parent: QWidget | None = None
        self.elevate: Callable[[list[str]], None] | None = None
        self.status: Callable[[str], None] = lambda _m: None

    def report(self, title: str, report: JsonObject) -> None:
        """Show results with a Finish-as-administrator button when needed."""
        ReportDialog(title, report, self.elevate, self.parent).exec()

    def text(self, title: str, text: str, name: str) -> None:
        """Show read-only text."""
        TextDialog(title, text, name, self.parent).exec()

    def confirm(self, title: str, summary: str, plan_id: str, *, typed: bool) -> bool:
        """Ask; Cancel is the default."""
        dialog = ConfirmDialog(title, summary, plan_id, typed=typed, parent=self.parent)
        return dialog.exec() == ConfirmDialog.DialogCode.Accepted

    def notice(self, message: str) -> None:
        """Show in the status bar."""
        self.status(message)

    def error(self, message: str) -> None:
        """Show a warning box."""
        QMessageBox.warning(self.parent, "Stayset", message)


@dataclass
class RecordingDialogs:
    """Dialogs for tests: records everything and answers confirmations."""

    answer: bool = True
    reports: list[tuple[str, JsonObject]] = field(default_factory=list)
    texts: list[tuple[str, str]] = field(default_factory=list)
    confirms: list[tuple[str, bool]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def report(self, title: str, report: JsonObject) -> None:
        """Record results."""
        self.reports.append((title, report))

    def text(self, title: str, text: str, name: str) -> None:
        """Record text."""
        del title
        self.texts.append((name, text))

    def confirm(self, title: str, summary: str, plan_id: str, *, typed: bool) -> bool:
        """Record and answer."""
        del summary
        self.confirms.append((f"{title}:{plan_id}", typed))
        return self.answer

    def notice(self, message: str) -> None:
        """Record a notice."""
        self.notices.append(message)

    def error(self, message: str) -> None:
        """Record an error."""
        self.errors.append(message)


@dataclass
class AppContext:
    """Dependencies of every page.

    Attributes:
        service: The one service the CLI also uses.
        helper: Runs admin operations (elevated helper, or in-process).
        tasks: Background work.
        dialogs: Modal interactions.
        machine: Whether new values go to this machine's section.
    """

    service: SettingsService
    helper: Helper
    tasks: Tasks
    dialogs: Dialogs
    machine: Callable[[], bool] = lambda: False
    refreshers: list[Callable[[], None]] = field(default_factory=list)

    @property
    def admin(self) -> bool:
        """Whether this process already has administrator rights."""
        return self.service.context.environment.is_admin

    def run(
        self,
        work: Callable[[], object],
        done: Callable[[object], None],
        *,
        refresh: bool = False,
    ) -> None:
        """Run work in the background; errors go to the error dialog."""

        def finished(result: object) -> None:
            done(result)
            if refresh:
                self.refresh()

        self.tasks.start(work, finished, self.dialogs.error)

    def refresh(self) -> None:
        """Ask every page to reload."""
        for refresher in self.refreshers:
            refresher()

    def elevated(self, op: str, done: Callable[[object], None], **args: object) -> None:
        """Run an allowed operation through the helper (one UAC prompt per session)."""
        self.run(lambda: self.helper.call(op, **args), done, refresh=True)
