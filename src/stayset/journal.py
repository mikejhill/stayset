"""Append-only journal of every change, so any run can be undone."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from stayset.exceptions import JournalError
from stayset.values import JsonObject

logger = logging.getLogger(__name__)

RUN_ID_FORMAT = "%Y%m%dT%H%M%S.%f"


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """One setting change: the state before it and the value written."""

    run_id: str
    timestamp: str
    source: str
    setting_id: str
    before: object
    after: object
    undo_of: str | None = None

    def to_dict(self) -> JsonObject:
        """Serialize to one JSON line."""
        return {
            "run": self.run_id,
            "ts": self.timestamp,
            "source": self.source,
            "setting": self.setting_id,
            "before": self.before,
            "after": self.after,
            "undo_of": self.undo_of,
        }

    @classmethod
    def from_dict(cls, data: object) -> JournalEntry:
        """Parse one JSON line.

        Raises:
            JournalError: If required fields are missing.
        """
        if not isinstance(data, dict):
            raise JournalError(f"journal line is not an object: {data!r}")
        try:
            undo_of = data.get("undo_of")
            return cls(
                run_id=str(data["run"]),
                timestamp=str(data["ts"]),
                source=str(data["source"]),
                setting_id=str(data["setting"]),
                before=data.get("before"),
                after=data.get("after"),
                undo_of=None if undo_of is None else str(undo_of),
            )
        except KeyError as err:
            raise JournalError(f"journal line missing {err}") from err


@dataclass(frozen=True, slots=True)
class JournalRun:
    """All changes made by one doctor/apply/undo invocation."""

    run_id: str
    timestamp: str
    source: str
    entries: tuple[JournalEntry, ...] = field(default_factory=tuple)
    undo_of: str | None = None
    undone: bool = False

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "run": self.run_id,
            "ts": self.timestamp,
            "source": self.source,
            "undo_of": self.undo_of,
            "undone": self.undone,
            "changes": [
                {"setting": e.setting_id, "after": e.after} for e in self.entries
            ],
        }


class Journal:
    """JSON-lines journal stored at ``path``."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._folder_ready = False
        self._last_run: datetime | None = None

    @property
    def path(self) -> Path:
        """The journal file."""
        return self._path

    def new_run_id(self) -> str:
        """A sortable id such as ``20261020T040537.123456``, unique per journal.

        The clock can return the same microsecond twice on Windows, which would
        merge two quick runs into one; later ids are bumped past the last one.
        """
        stamp = datetime.now(UTC)
        if self._last_run is not None and stamp <= self._last_run:
            stamp = self._last_run + timedelta(microseconds=1)
        self._last_run = stamp
        return stamp.strftime(RUN_ID_FORMAT)

    @staticmethod
    def now() -> str:
        """Current UTC time in ISO-8601."""
        return datetime.now(UTC).isoformat(timespec="seconds")

    def append(self, entry: JournalEntry) -> None:
        """Append one entry, flushing immediately.

        Raises:
            JournalError: If the journal cannot be written.
        """
        try:
            # One mkdir per journal: a large run appends thousands of entries.
            if not self._folder_ready:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._folder_ready = True
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
        except (OSError, TypeError, ValueError) as err:
            raise JournalError(f"Cannot write journal {self._path}: {err}") from err

    def entries(self) -> list[JournalEntry]:
        """Every entry, oldest first. Corrupt lines are skipped with a warning."""
        if not self._path.exists():
            return []
        result: list[JournalEntry] = []
        try:
            lines = self._path.read_text(encoding="utf-8").splitlines()
        except OSError as err:
            raise JournalError(f"Cannot read journal {self._path}: {err}") from err
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                result.append(JournalEntry.from_dict(json.loads(line)))
            except (json.JSONDecodeError, JournalError) as err:
                logger.warning("Skipping journal line %d: %s", number, err)
        return result

    def runs(self) -> list[JournalRun]:
        """Runs grouped from entries, newest first, with ``undone`` resolved."""
        grouped: dict[str, list[JournalEntry]] = {}
        for entry in self.entries():
            grouped.setdefault(entry.run_id, []).append(entry)
        undone = {
            entries[0].undo_of
            for entries in grouped.values()
            if entries[0].undo_of is not None
        }
        runs = [
            JournalRun(
                run_id=run_id,
                timestamp=entries[0].timestamp,
                source=entries[0].source,
                entries=tuple(entries),
                undo_of=entries[0].undo_of,
                undone=run_id in undone,
            )
            for run_id, entries in grouped.items()
        ]
        return sorted(runs, key=lambda run: run.run_id, reverse=True)

    def find(self, run_id: str | None) -> JournalRun:
        """A run by id, or the newest run that is not an undo and not undone.

        Raises:
            JournalError: If no such run exists.
        """
        runs = self.runs()
        if run_id is None:
            for run in runs:
                if run.undo_of is None and not run.undone:
                    return run
            raise JournalError("Nothing to undo: no changes recorded yet")
        for run in runs:
            if run.run_id == run_id:
                return run
        raise JournalError(f"No run '{run_id}' in the journal")
