"""The UX contract: every promise names tests that exist."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

pytestmark = pytest.mark.ux

ROOT: Final = Path(__file__).resolve().parents[2]
CONTRACT: Final = ROOT / "docs" / "design" / "ux-contract.md"
ROW: Final = re.compile(r"^\| (UX-\d\d) \| (.+?) \| (.+?) \|$")


class Contract:
    """The promise table and the test suite's function names."""

    @staticmethod
    def rows() -> list[tuple[str, str, list[str]]]:
        """``(id, promise, evidence)`` for every row."""
        rows: list[tuple[str, str, list[str]]] = []
        for line in CONTRACT.read_text(encoding="utf-8").splitlines():
            match = ROW.match(line)
            if match:
                evidence = re.findall(r"`(test_\w+)`", match.group(3))
                rows.append((match.group(1), match.group(2), evidence))
        return rows

    @staticmethod
    def test_names() -> set[str]:
        """Every test function defined under tests/."""
        names: set[str] = set()
        for path in (ROOT / "tests").rglob("test_*.py"):
            names |= set(re.findall(r"def (test_\w+)\(", path.read_text("utf-8")))
        return names


class TestUxContract:
    """The contract is complete and its evidence is real."""

    def test_ids_are_unique_and_in_order(self) -> None:
        """UX-01, UX-02, ... with no gaps or repeats."""
        ids = [row[0] for row in Contract.rows()]
        assert ids == [f"UX-{n:02d}" for n in range(1, len(ids) + 1)]

    def test_every_promise_names_existing_tests(self) -> None:
        """A promise without a test is a bug in the contract."""
        names = Contract.test_names()
        missing = {
            row_id: [t for t in evidence if t not in names] or ["(no tests named)"]
            for row_id, _, evidence in Contract.rows()
            if not evidence or any(t not in names for t in evidence)
        }
        assert missing == {}
