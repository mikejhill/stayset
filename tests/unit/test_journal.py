"""Tests for the change journal."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from stayset.exceptions import JournalError
from stayset.journal import Journal, JournalEntry

pytestmark = pytest.mark.unit


class Build:
    """Builders for journal entries."""

    @staticmethod
    def entry(
        run: str, setting: str = "a.a", undo_of: str | None = None
    ) -> JournalEntry:
        """Build a journal entry for a run."""
        return JournalEntry(
            run,
            "2026-01-01T00:00:00+00:00",
            "undo" if undo_of is not None else "doctor",
            setting,
            {"b": 1},
            after=True,
            undo_of=undo_of,
        )


class TestJournalEntry:
    """Tests for JournalEntry."""

    def test_round_trip(self) -> None:
        """Entries survive a dict round trip."""
        original = Build.entry("r1", undo_of="r0")
        assert JournalEntry.from_dict(original.to_dict()) == original

    @pytest.mark.parametrize("data", [[], {"run": "r"}, "x"])
    def test_rejects_bad_lines(self, data: object) -> None:
        """Malformed entry data raises JournalError."""
        with pytest.raises(JournalError):
            JournalEntry.from_dict(data)


class TestJournal:
    """Tests for Journal."""

    def test_empty(self, journal: Journal) -> None:
        """An empty journal has no entries and nothing to undo."""
        assert journal.entries() == []
        assert journal.runs() == []
        with pytest.raises(JournalError, match="Nothing to undo"):
            journal.find(None)

    def test_run_ids_never_repeat(self, journal: Journal) -> None:
        """Quick runs get distinct, increasing ids even within one clock tick."""
        ids = [journal.new_run_id() for _ in range(200)]
        assert len(set(ids)) == 200, "two runs shared an id"
        assert ids == sorted(ids), "ids must sort in creation order"

    def test_ids_and_time(self, journal: Journal) -> None:
        """Run ids are timestamps and times are UTC."""
        assert re.fullmatch(r"\d{8}T\d{6}\.\d{6}", journal.new_run_id())
        assert Journal.now().endswith("+00:00")

    def test_groups_runs_newest_first(self, journal: Journal) -> None:
        """Groups runs newest first."""
        journal.append(Build.entry("r1", "a.a"))
        journal.append(Build.entry("r1", "b.b"))
        journal.append(Build.entry("r2", "c.c"))
        runs = journal.runs()
        assert [r.run_id for r in runs] == ["r2", "r1"]
        assert [e.setting_id for e in runs[1].entries] == ["a.a", "b.b"]
        assert runs[0].to_dict()["changes"] == [{"setting": "c.c", "after": True}]

    def test_find_skips_undone_and_undo_runs(self, journal: Journal) -> None:
        """Find skips undone and undo runs."""
        journal.append(Build.entry("r1"))
        journal.append(Build.entry("r2"))
        journal.append(Build.entry("r3", undo_of="r2"))
        runs = {r.run_id: r for r in journal.runs()}
        assert runs["r2"].undone
        assert not runs["r1"].undone
        assert journal.find(None).run_id == "r1"
        assert journal.find("r3").undo_of == "r2"
        with pytest.raises(JournalError, match="No run 'r9'"):
            journal.find("r9")

    def test_nothing_left_to_undo(self, journal: Journal) -> None:
        """Nothing left to undo."""
        journal.append(Build.entry("r1"))
        journal.append(Build.entry("r2", undo_of="r1"))
        with pytest.raises(JournalError, match="Nothing to undo"):
            journal.find(None)

    def test_skips_corrupt_lines(
        self, journal: Journal, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Corrupt lines are skipped with a warning."""
        journal.append(Build.entry("r1"))
        with journal.path.open("a") as handle:
            handle.write("{broken\n\n[]\n")
        assert len(journal.entries()) == 1
        assert "Skipping journal line 2" in caplog.text

    def test_write_failure(self, tmp_path: Path) -> None:
        """An unwritable journal raises JournalError."""
        blocker = tmp_path / "file"
        blocker.write_text("x")
        with pytest.raises(JournalError, match="Cannot write"):
            Journal(blocker / "j.jsonl").append(Build.entry("r"))

    def test_unserializable_snapshot(self, journal: Journal) -> None:
        """A snapshot that cannot be serialized raises JournalError."""
        bad = JournalEntry("r", "t", "doctor", "a.a", object(), None)
        with pytest.raises(JournalError):
            journal.append(bad)

    def test_read_failure(self, tmp_path: Path) -> None:
        """An unreadable journal raises JournalError."""
        (tmp_path / "j").mkdir()
        with pytest.raises(JournalError, match="Cannot read"):
            Journal(tmp_path / "j").entries()
