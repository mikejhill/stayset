"""Background work for the app, so the window never freezes."""

from __future__ import annotations

from collections.abc import Callable
from typing import override

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from stayset.exceptions import AppError


class _Signals(QObject):
    """Signals a task emits back on the UI thread."""

    done = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    """One unit of work on the thread pool."""

    def __init__(self, work: Callable[[], object]) -> None:
        super().__init__()
        self.signals = _Signals()
        self._work = work

    @override
    def run(self) -> None:
        """Run the work and report the result or the error."""
        try:
            result = self._work()
        except AppError as err:
            self.signals.failed.emit(str(err))
            return
        except Exception as err:  # noqa: BLE001 - boundary: show every failure in the window
            self.signals.failed.emit(f"Unexpected error: {err!r}")
            return
        self.signals.done.emit(result)


class Tasks:
    """Starts work on a thread pool, or inline when ``synchronous`` (tests)."""

    def __init__(self, *, synchronous: bool = False) -> None:
        self._synchronous = synchronous
        self._pool = QThreadPool.globalInstance()
        self._live: set[_Task] = set()

    def start(
        self,
        work: Callable[[], object],
        done: Callable[[object], None],
        failed: Callable[[str], None],
    ) -> None:
        """Run ``work``, then ``done`` with its result or ``failed`` with a message."""
        if self._synchronous:
            try:
                result = work()
            except AppError as err:
                failed(str(err))
                return
            done(result)
            return
        task = _Task(work)
        self._live.add(task)
        task.signals.done.connect(done)
        task.signals.failed.connect(failed)
        task.signals.done.connect(lambda _r: self._live.discard(task))
        task.signals.failed.connect(lambda _m: self._live.discard(task))
        task.setAutoDelete(False)
        self._pool.start(task)
